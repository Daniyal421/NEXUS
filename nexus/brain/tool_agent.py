import json
import re
from typing import Any

from nexus.brain.assistant import NexusAssistant
from nexus.tools.executor import ToolExecutionError, ToolExecutor
from nexus.tools.registry import ToolRegistry


class ToolAgent:
    """Voice-friendly desktop agent with ordered action execution."""

    APPLICATIONS = {
        "zen": "Zen Browser",
        "firefox": "Firefox",
        "terminal": "Terminal",
        "files": "File Manager",
    }

    APP_ALIASES = {
        "zen browser": "zen",
        "my browser": "zen",
        "the browser": "zen",
        "a browser": "zen",
        "browser": "zen",
        "zen": "zen",
        "firefox browser": "firefox",
        "firefox": "firefox",
        "kitty": "terminal",
        "terminal": "terminal",
        "file manager": "files",
        "thunar": "files",
        "files": "files",
    }

    LAUNCH_ALIASES = {
        **APP_ALIASES,
    }

    def __init__(
        self,
        assistant: NexusAssistant,
        registry: ToolRegistry,
        executor: ToolExecutor,
    ) -> None:
        self.assistant = assistant
        self.registry = registry
        self.executor = executor

        # Kept for compatibility with the existing voice listener.
        # Closing a uniquely identified window no longer creates a
        # text-based yes/no confirmation state.
        self.pending_confirmation: dict[str, Any] | None = None
        self.pending_window_selection: dict[str, Any] | None = None

    def _display_name(self, name: str) -> str:
        return self.APPLICATIONS.get(name, name)

    def _resolve_application(self, text: str) -> str | None:
        normalized = text.casefold()

        for phrase, app_name in sorted(
            self.APP_ALIASES.items(),
            key=lambda item: len(item[0]),
            reverse=True,
        ):
            if re.search(
                rf"(?<!\w){re.escape(phrase)}(?!\w)",
                normalized,
            ):
                return app_name

        if any(
            word in normalized.split()
            for word in ("it", "that", "this")
        ):
            return self.assistant.context.last_application

        return None

    @staticmethod
    def _split_sequence(text: str) -> list[str]:
        """Split ordered commands without splitting ordinary conjunctions."""
        parts = re.split(
            r"\s*(?:,\s*then\s+|\s+then\s+|\s+after that\s+|\s+and then\s+)",
            text.strip(),
            flags=re.IGNORECASE,
        )

        expanded: list[str] = []

        for part in parts:
            # Split "open Firefox and list windows", but not
            # ordinary phrases such as "open Firefox and Zen".
            subparts = re.split(
                r"\s+and\s+(?="
                r"open\b|launch\b|start\b|close\b|shut\b|quit\b|exit\b|"
                r"focus\b|switch to\b|bring\b|go to\b|list\b|show\b|"
                r"display\b|tell me\b|what\b|which\b"
                r")",
                part,
                flags=re.IGNORECASE,
            )
            expanded.extend(subparts)

        return [
            part.strip(" ,.!?")
            for part in expanded
            if part.strip(" ,.!?")
        ]

    @staticmethod
    def _is_window_list_request(text: str) -> bool:
        normalized = text.casefold().strip()

        exact_phrases = (
            "list all my open windows",
            "list all open windows",
            "list my currently open windows",
            "list my windows",
            "list open windows",
            "show all my open windows",
            "show all open windows",
            "show my open windows",
            "show open windows",
            "what windows are open",
            "what windows are currently open",
            "which windows are open",
            "what applications are running",
            "what apps are running",
            "list running applications",
            "show running applications",
            "show all running applications",
            "display all open windows",
        )

        if any(phrase in normalized for phrase in exact_phrases):
            return True

        has_action = re.search(
            r"\b(list|show|display|enumerate|tell me|what|which)\b",
            normalized,
        )
        has_target = re.search(
            r"\b(windows?|apps?|applications?)\b",
            normalized,
        )
        has_state = re.search(
            r"\b(open|opened|running|active)\b",
            normalized,
        )

        return bool(has_action and has_target and has_state)

    @staticmethod
    def _window_title(window: dict[str, Any]) -> str:
        return str(window.get("title") or "").strip() or "(untitled window)"

    async def _get_windows(self, app_name: str) -> list[dict[str, Any]]:
        result = await self.executor.execute(
            "get_running_applications",
            {},
        )

        if not isinstance(result, list):
            return []

        return [
            item
            for item in result
            if isinstance(item, dict)
            and item.get("application") == app_name
            and str(item.get("address", "")).startswith("0x")
        ]

    async def _list_all_windows(self) -> str:
        result = await self.executor.execute("get_all_windows", {})
        windows = result if isinstance(result, list) else []

        if not windows:
            return "Hyprland reports no open windows."

        lines = [f"Hyprland reports {len(windows)} open windows:"]

        for index, window in enumerate(windows, start=1):
            if not isinstance(window, dict):
                continue

            title = str(window.get("title") or "(untitled)")
            app_class = str(window.get("class") or "unknown")
            workspace = str(window.get("workspace") or "?")
            visibility = (
                "visible" if window.get("visible") else "not visible"
            )

            lines.append(
                f"{index}. {title} "
                f"[{app_class}; workspace {workspace}; {visibility}]"
            )

        return "\n".join(lines)

    def _remember_window(
        self,
        app_name: str,
        window: dict[str, Any],
    ) -> None:
        self.assistant.context.remember_application(
            app_name,
            window_address=str(window["address"]),
            window_title=str(window.get("title") or ""),
        )

    def _selection_prompt(
        self,
        app_name: str,
        windows: list[dict[str, Any]],
    ) -> str:
        lines = [
            f"I found {len(windows)} {self._display_name(app_name)} windows.",
            "Which one should I close? Say its number or title.",
        ]

        for index, window in enumerate(windows, start=1):
            lines.append(f"{index}. {self._window_title(window)}")

        lines.append("Say cancel to leave them open.")
        return "\n".join(lines)

    @staticmethod
    def _select_window(
        text: str,
        windows: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        choice = text.strip().strip(" .!?")
        candidate = choice

        match = re.fullmatch(
            r"(?:window|number|option)\s+(\d+)",
            choice,
            flags=re.IGNORECASE,
        )
        if match:
            candidate = match.group(1)

        if candidate.isdigit():
            index = int(candidate) - 1
            if 0 <= index < len(windows):
                return windows[index]
            return None

        exact = [
            window for window in windows
            if ToolAgent._window_title(window).casefold()
            == choice.casefold()
        ]
        if len(exact) == 1:
            return exact[0]

        partial = [
            window for window in windows
            if choice
            and choice.casefold()
            in ToolAgent._window_title(window).casefold()
        ]

        return partial[0] if len(partial) == 1 else None

    async def _close_window(
        self,
        app_name: str,
        window: dict[str, Any],
    ) -> str:
        address = str(window.get("address") or "")

        if not address.startswith("0x"):
            return "I couldn't verify the target window address, so I left it open."

        self._remember_window(app_name, window)

        try:
            result = await self.executor.execute(
                "close_application",
                {
                    "name": app_name,
                    "window_address": address,
                },
                confirmed=True,
            )
        except (KeyError, ToolExecutionError) as exc:
            return f"I couldn't close the window: {exc}"

        status = result.get("status") if isinstance(result, dict) else None

        if status == "close_requested":
            self.assistant.context.forget_application()
            return (
                f"Close requested for {self._display_name(app_name)}: "
                f"{self._window_title(window)}."
            )

        if status == "window_not_found":
            self.assistant.context.forget_application()
            return (
                f"That {self._display_name(app_name)} window was no longer open."
            )

        return (
            "The close request did not return a confirmed success: "
            + json.dumps(result, default=str)
        )

    async def _launch_step(self, app_name: str) -> tuple[str, bool]:
        result = await self.executor.execute(
            "open_application",
            {"name": app_name},
        )

        if not isinstance(result, dict):
            return "The application returned an invalid launch result.", False

        status = result.get("status")
        title = str(result.get("window_title") or "")
        address = str(result.get("window_address") or "")

        if status == "window_detected":
            if address.startswith("0x"):
                self.assistant.context.remember_application(
                    app_name,
                    window_address=address,
                    window_title=title,
                )
            else:
                self.assistant.context.remember_application(app_name)

            message = f"{self._display_name(app_name)} opened"
            if title:
                message += f": {title}"
            else:
                message += "."
            return message, True

        if status in {"launched_window_not_detected", "launched"}:
            self.assistant.context.remember_application(app_name)
            waited = result.get("waited_seconds", 5)
            return (
                f"{self._display_name(app_name)} was launched, but I "
                f"couldn't verify its window within {waited} seconds.",
                False,
            )

        return f"Launching {self._display_name(app_name)} failed: {result}", False

    async def _focus_application(self, app_name: str) -> str:
        windows = await self._get_windows(app_name)

        if not windows:
            return f"No open {self._display_name(app_name)} window was found."

        if len(windows) > 1:
            titles = ", ".join(self._window_title(w) for w in windows)
            return (
                f"There are multiple {self._display_name(app_name)} windows: "
                f"{titles}. Tell me which window to focus."
            )

        window = windows[0]
        await self.executor.execute(
            "focus_window",
            {"window_address": str(window["address"])},
        )
        self._remember_window(app_name, window)

        return (
            f"Focus requested for {self._display_name(app_name)}: "
            f"{self._window_title(window)}."
        )

    def _focus_target(self, step: str) -> str | None:
        normalized = step.casefold().strip()

        for prefix in ("focus ", "switch to ", "bring ", "go to "):
            if normalized.startswith(prefix):
                target = normalized[len(prefix):].strip()
                target = target.removesuffix(" to the front")
                target = target.removeprefix("my ")
                return target

        return None

    @staticmethod
    def _launch_target(step: str) -> str | None:
        normalized = step.casefold().strip()

        for prefix in ("open ", "launch ", "start "):
            if normalized.startswith(prefix):
                return normalized[len(prefix):].strip(" .!?")

        return None

    async def _execute_steps(self, steps: list[str]) -> str:
        outcomes: list[str] = []

        for index, step in enumerate(steps):
            normalized = step.casefold().strip()
            remaining_steps = steps[index + 1:]

            try:
                if self._is_window_list_request(normalized):
                    outcomes.append(
                        f"Step {index + 1}: {await self._list_all_windows()}"
                    )
                    continue

                focus_target = self._focus_target(normalized)
                if focus_target is not None:
                    app_name = self._resolve_application(focus_target)
                    if app_name is None:
                        outcomes.append(
                            f"Step {index + 1}: I couldn't identify which "
                            "application to focus."
                        )
                        break

                    message = await self._focus_application(app_name)
                    outcomes.append(f"Step {index + 1}: {message}")
                    continue

                if normalized.startswith(
                    ("close ", "shut ", "quit ", "exit ")
                ):
                    app_name = self._resolve_application(normalized)

                    if app_name is None:
                        outcomes.append(
                            f"Step {index + 1}: I couldn't safely identify "
                            "which application to close."
                        )
                        break

                    windows = await self._get_windows(app_name)

                    if not windows:
                        outcomes.append(
                            f"Step {index + 1}: No identifiable open "
                            f"{self._display_name(app_name)} window was found."
                        )
                        continue

                    if len(windows) > 1:
                        self.pending_window_selection = {
                            "application": app_name,
                            "windows": windows,
                            "remaining_steps": remaining_steps,
                        }
                        outcomes.append(
                            f"Step {index + 1}: "
                            + self._selection_prompt(app_name, windows)
                        )
                        return "\n\n".join(outcomes)

                    message = await self._close_window(app_name, windows[0])
                    outcomes.append(f"Step {index + 1}: {message}")

                    if "did not return a confirmed success" in message:
                        outcomes.append("Remaining steps were not run.")
                        break

                    continue

                launch_target = self._launch_target(normalized)
                if launch_target is not None:
                    app_name = self.LAUNCH_ALIASES.get(launch_target)

                    if app_name is None:
                        outcomes.append(
                            f"Step {index + 1}: I don't know how to launch "
                            f"'{launch_target}'."
                        )
                        break

                    message, verified = await self._launch_step(app_name)
                    outcomes.append(f"Step {index + 1}: {message}")

                    if not verified:
                        outcomes.append("Remaining steps were not run.")
                        break

                    continue

                outcomes.append(
                    f"Step {index + 1} is not a supported desktop action: "
                    f"'{step}'. Remaining steps were not run."
                )
                break

            except (KeyError, ToolExecutionError) as exc:
                outcomes.append(f"Step {index + 1} failed: {exc}")
                outcomes.append("Remaining steps were not run.")
                break
            except Exception as exc:
                outcomes.append(
                    f"Step {index + 1} failed with "
                    f"{type(exc).__name__}: {exc}"
                )
                outcomes.append("Remaining steps were not run.")
                break

        return "\n\n".join(outcomes) or "I couldn't identify any actions to run."

    def _is_deterministic_request(self, text: str) -> bool:
        normalized = text.casefold().strip()

        return (
            self._is_window_list_request(normalized)
            or self._focus_target(normalized) is not None
            or normalized.startswith(("close ", "shut ", "quit ", "exit "))
            or self._launch_target(normalized) is not None
            or any(
                phrase in normalized
                for phrase in (
                    "my browser",
                    "the browser",
                    "a browser",
                    "pull up browser",
                    "bring up browser",
                    "get browser up",
                )
            )
        )

    async def handle(self, user_text: str) -> str:
        text = user_text.strip()
        normalized = text.casefold().strip()
        context = self.assistant.context

        if not text:
            return "I didn't hear a command."

        # Resolve a voice answer to a pending multi-window selection.
        if self.pending_window_selection is not None:
            pending = self.pending_window_selection

            if normalized in {
                "cancel", "never mind", "nevermind", "leave them open",
            }:
                self.pending_window_selection = None
                reply = "Cancelled. No window was closed."
                remaining = pending.get("remaining_steps", [])

                if remaining:
                    reply += "\n\n" + await self._execute_steps(remaining)
            else:
                selected = self._select_window(text, pending["windows"])

                if selected is None:
                    reply = (
                        "I couldn't identify that window. Say its number "
                        "or a unique part of its title, or say cancel."
                    )
                else:
                    self.pending_window_selection = None
                    app_name = pending["application"]
                    reply = await self._close_window(app_name, selected)

                    remaining = pending.get("remaining_steps", [])
                    if remaining:
                        reply += "\n\n" + await self._execute_steps(remaining)

            context.add_user(text)
            context.add_assistant(reply)
            return reply

        # Deterministic actions are handled without an LLM planning round trip.
        steps = self._split_sequence(text)

        if len(steps) > 1 or self._is_deterministic_request(text):
            context.add_user(text)

            if len(steps) == 1:
                # Natural "bring up the browser" phrasing.
                if (
                    any(
                        phrase in normalized
                        for phrase in (
                            "my browser",
                            "the browser",
                            "a browser",
                            "pull up browser",
                            "bring up browser",
                            "get browser up",
                        )
                    )
                    and "firefox" not in normalized
                ):
                    reply, _ = await self._launch_step("zen")
                else:
                    reply = await self._execute_steps(steps)
            else:
                reply = await self._execute_steps(steps)

            context.add_assistant(reply)
            return reply

        return await self._handle_with_tools(text)

    def _build_tool_schemas(self) -> list[dict[str, Any]]:
        schemas = []

        for tool in self.registry.list_tools():
            name = tool["name"]
            description = tool["description"]

            if name == "open_application":
                parameters = {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "enum": ["zen", "firefox", "terminal", "files"],
                        }
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                }
                description = (
                    "Launch an allowlisted desktop application. "
                    "Use Zen as the default browser unless Firefox is requested."
                )
            elif name == "focus_window":
                parameters = {
                    "type": "object",
                    "properties": {
                        "window_address": {"type": "string"},
                    },
                    "required": ["window_address"],
                    "additionalProperties": False,
                }
            elif name == "close_application":
                parameters = {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "enum": ["zen", "firefox", "terminal", "files"],
                        },
                        "window_address": {"type": "string"},
                    },
                    "required": ["name", "window_address"],
                    "additionalProperties": False,
                }
                description = (
                    "Close one specific allowlisted window. Use an exact "
                    "address returned by a window-listing tool."
                )
            else:
                parameters = {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                }

            schemas.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters,
                },
            })

        return schemas

    async def _handle_with_tools(self, user_text: str) -> str:
        model = self.assistant.router.select(self.assistant.tier)
        messages = list(self.assistant.context.get_messages())

        instructions = (
            "You are NEXUS, a local desktop assistant controlled primarily "
            "by voice. Interpret the user's intent naturally. Use registered "
            "tools for desktop actions. Zen is the default browser unless "
            "Firefox is explicitly requested. Never invent window addresses, "
            "tool names, tool results, or claim an action succeeded without "
            "evidence. Ask a concise clarification if a target is ambiguous. "
            "A tool call is not proof that an application closed."
        )

        if messages and messages[0].get("role") == "system":
            messages[0] = {
                **messages[0],
                "content": messages[0].get("content", "") + "\n\n" + instructions,
            }
        else:
            messages.insert(0, {
                "role": "system",
                "content": instructions,
            })

        messages.append({"role": "user", "content": user_text})

        response = await self.assistant.client.chat_completion(
            messages,
            model=model,
            tools=self._build_tool_schemas(),
        )

        message = response.get("message", {})
        if not isinstance(message, dict):
            raise RuntimeError("Ollama returned an invalid assistant message.")

        tool_calls = message.get("tool_calls") or []
        context = self.assistant.context
        context.add_user(user_text)

        if not tool_calls:
            reply = str(message.get("content") or "").strip()
            if not reply:
                reply = "I didn't receive a usable response. Please try again."
            context.add_assistant(reply)
            return reply

        messages.append(message)
        registered_names = {
            tool["name"] for tool in self.registry.list_tools()
        }

        for call in tool_calls:
            function = call.get("function", {})
            name = function.get("name")
            arguments = function.get("arguments", {})

            if (
                not isinstance(name, str)
                or name not in registered_names
                or not isinstance(arguments, dict)
            ):
                tool_name = "unknown"
                result: Any = {"error": "Unknown tool or malformed tool call."}

            elif name == "close_application":
                app_name = arguments.get("name")

                if app_name not in self.APPLICATIONS:
                    result = {"error": "Invalid application name."}
                else:
                    try:
                        windows = await self._get_windows(app_name)

                        if not windows:
                            result = {
                                "status": "window_not_found",
                                "application": app_name,
                            }
                        elif len(windows) > 1:
                            self.pending_window_selection = {
                                "application": app_name,
                                "windows": windows,
                                "remaining_steps": [],
                            }
                            result = {
                                "status": "window_selection_required",
                                "application": app_name,
                                "count": len(windows),
                            }
                        else:
                            result = {
                                "status": "close_requested",
                                "message": await self._close_window(
                                    app_name,
                                    windows[0],
                                ),
                            }
                    except (KeyError, ToolExecutionError) as exc:
                        result = {"error": str(exc)}

                tool_name = name

            else:
                tool_name = name

                try:
                    result = await self.executor.execute(name, arguments)
                except (KeyError, ToolExecutionError) as exc:
                    result = {"error": str(exc)}
                except Exception as exc:
                    result = {
                        "error": f"Tool failure: {type(exc).__name__}",
                    }

            messages.append({
                "role": "tool",
                "tool_name": tool_name,
                "content": json.dumps(result, default=str),
            })

        if self.pending_window_selection is not None:
            pending = self.pending_window_selection
            reply = self._selection_prompt(
                pending["application"],
                pending["windows"],
            )
            context.add_assistant(reply)
            return reply

        messages.append({
            "role": "system",
            "content": (
                "Summarize actual tool results accurately. Report failures "
                "honestly. Never claim a requested close means the window "
                "has definitely exited."
            ),
        })

        final_result = await self.assistant.client.chat_completion(
            messages,
            model=model,
        )
        final_message = final_result.get("message", {})
        reply = (
            str(final_message.get("content") or "").strip()
            if isinstance(final_message, dict)
            else ""
        )

        if not reply:
            reply = "The tools returned results, but I couldn't summarize them."

        context.add_assistant(reply)
        return reply
