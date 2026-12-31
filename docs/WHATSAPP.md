# Chat with NEXUS on WhatsApp

NEXUS can answer you on WhatsApp through Meta's **official WhatsApp Business Cloud API**.
Meta's free test number is enough for personal use. Nothing is reverse-engineered, and your
personal WhatsApp account isn't touched.

**How it works.** Your phone sends a message to the test number. Meta delivers it to NEXUS's webhook
through a Cloudflare quick tunnel, which runs only while the bot is on. NEXUS answers through
Meta's API.

**Safety rules:**

- Only messages from `whatsapp.owner_number` (you) are answered. Everyone else is ignored.
- Every webhook call must carry Meta's signature, made with your app secret. Calls without it
  are refused before they are read.
- The local server listens on `127.0.0.1` only. The tunnel closes when you turn the bot off
  or quit NEXUS.
- Risky actions still need your OK **on the PC**. On WhatsApp, NEXUS tells you what's waiting.
- Replies that look like they contain a password or key are not sent.
- Voice notes are transcribed on your PC with Whisper.

## Quick setup

Create the app (step 1 below), send yourself the test message (step 2), and make the system-user
token (step 3). Then run:

```bash
nexus --setup-whatsapp
```

Paste the token and the App secret (**App settings → Basic**) when asked; nothing is shown or
printed. It finds the app, your WhatsApp account and the phone number from the token, saves
everything, and turns the bot on. The manual steps below do the same by hand.

## One-time setup (about 15 minutes)

Meta's dashboard as of 2027: apps are built around **use cases**, and the WhatsApp pages live
under **Use cases → Connect with customers through WhatsApp → Customize**.

1. At <https://developers.facebook.com/apps>, choose **Create App**. Pick the **Connect with
   customers through WhatsApp** use case, select or create a **business portfolio**, then
   **Create app**. You land on **Customize use case → Quickstart**. Later you can get back via
   **Use cases** (pencil icon) → **Customize**.
2. **Quickstart → Start using the API** opens **API Setup**:
   - If asked, connect a messaging account: pick one, or **Create a WhatsApp Business account**.
   - In **From**, keep the free **test number**. Copy its **Phone number ID** (a long number, not
     the phone number itself) and the **WhatsApp Business Account ID**.
   - In **To**, add your own number, enter the code WhatsApp sends you, and **Send message** once.
     Reply to that test message; that opens Meta's 24-hour reply window.
3. Get a token that lasts. **Generate access token** on API Setup only lasts about a day.
   - Open <https://business.facebook.com/latest/settings> → **System users** → **Add**.
   - **Assign assets**: your app with **Full control → Manage app**, and your WhatsApp account
     with **Full control → Manage WhatsApp Business accounts**.
   - **Generate token**: pick the app, choose **Never** as the expiry if offered (otherwise 60
     days, and redo this before it runs out), and tick `business_management`,
     `whatsapp_business_messaging` and `whatsapp_business_management`.
4. **App settings → Basic** (left menu): copy the **App ID**, and the **App secret** (**Show**).
5. Save the secrets, in your own terminal. They never go in `config.toml`:

   ```bash
   mkdir -p ~/.config/nexus/secrets && chmod 700 ~/.config/nexus/secrets
   read -rs TOKEN && printf %s "$TOKEN" > ~/.config/nexus/secrets/whatsapp_token.key
   read -rs SECRET && printf %s "$SECRET" > ~/.config/nexus/secrets/whatsapp_app_secret.key
   chmod 600 ~/.config/nexus/secrets/whatsapp_*.key
   ```

   The webhook verify token is made for you (`whatsapp_verify.key`), or write your own phrase there.
6. Install the tunnel program if it's missing: `sudo pacman -S cloudflared` (macOS:
   `brew install cloudflared`). It needs no Cloudflare account.
7. Add this to `~/.config/nexus/config.toml`:

   ```toml
   [whatsapp]
   owner_number = "+44 7700 900123"        # your own number
   phone_number_id = "123456789012345"
   business_account_id = "987654321098765" # links your WhatsApp account to the app
   app_id = "1234567890"                   # NEXUS sets the webhook address by itself
   enabled = true                          # start with NEXUS; or say "turn on the WhatsApp bot"
   ```

8. Restart NEXUS (or say "turn on the WhatsApp bot"). With `app_id` and `business_account_id`
   set, it registers the webhook (callback URL, verify token, the **messages** field) and links
   your WhatsApp account to the app every time it starts. You don't need to fill in **Configuration
   → Webhooks** yourself. If it can't, the sidebar says why.

Now message the **test number** from your phone, for example: "what's on my calendar today?"

## Using it

- "turn on the WhatsApp bot" / "turn off the WhatsApp bot" / "is the WhatsApp bot on?"
- If you have a server or domain of your own, set `whatsapp.public_url` (an HTTPS address that
  forwards to `127.0.0.1:8787`) to use it instead of a quick tunnel.
- Meta's rules: you message first. NEXUS can then reply freely for 24 hours, and the 24 hours
  start again with every message you send.

## Turning it off for good

Set `enabled = false`, or delete the `[whatsapp]` table. Delete the two `.key` files, and the
Meta app too if you like.
