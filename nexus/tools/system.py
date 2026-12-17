
import platform
import shutil


def get_system_status() -> dict[str, str | None]:
    return {
        "operating_system": platform.system(),
        "release": platform.release(),
        "architecture": platform.machine(),
        "python_version": platform.python_version(),
        "ollama_path": shutil.which("ollama"),
    }
