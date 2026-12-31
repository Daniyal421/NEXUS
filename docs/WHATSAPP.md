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

## One-time setup (about 10 minutes)

1. Create a Meta developer account at <https://developers.facebook.com>. It's free.
2. **My Apps → Create app.** Choose **Other → Business**, give it any name, and create it.
3. Add the **WhatsApp** product. Under **WhatsApp → API Setup**:
   - note the **Phone number ID** of the test number;
   - under **To**, add your own phone number and confirm the code WhatsApp sends you.
4. Get a long-lived access token. The token on the API Setup page expires after 24 hours.
   - Go to **Business settings → Users → System users → Add**.
   - Give the system user **Full control** of the app.
   - Choose **Generate token** with the `whatsapp_business_messaging` and
     `whatsapp_business_management` permissions.
5. Copy the **App ID** and **App secret** from **App settings → Basic**.
6. Save the secrets. They never go in `config.toml`:

   ```bash
   mkdir -p ~/.config/nexus/secrets && chmod 700 ~/.config/nexus/secrets
   read -rs TOKEN && printf %s "$TOKEN" > ~/.config/nexus/secrets/whatsapp_token.key
   read -rs SECRET && printf %s "$SECRET" > ~/.config/nexus/secrets/whatsapp_app_secret.key
   chmod 600 ~/.config/nexus/secrets/whatsapp_*.key
   ```

   You can use the keyring instead:
   `secret-tool store --label "NEXUS WhatsApp" service nexus account whatsapp_token`
   (and the same with `whatsapp_app_secret`).
7. Install the tunnel program: `sudo pacman -S cloudflared` (macOS: `brew install cloudflared`).
   It needs no Cloudflare account.
8. Add this to `~/.config/nexus/config.toml`:

   ```toml
   [whatsapp]
   owner_number = "+44 7700 900123"   # your own number
   phone_number_id = "123456789012345"
   app_id = "1234567890"              # lets NEXUS set the webhook address by itself
   enabled = true                     # start with NEXUS; or say "turn on the WhatsApp bot"
   ```

9. In the app's **WhatsApp → Configuration → Webhook fields**, subscribe to **messages**.

Now message the test number from your phone, for example: "what's on my calendar today?"

## Using it

- "turn on the WhatsApp bot" / "turn off the WhatsApp bot" / "is the WhatsApp bot on?"
- If you have a server or domain of your own, set `whatsapp.public_url` (an HTTPS address that
  forwards to `127.0.0.1:8787`) to use it instead of a quick tunnel.
- Meta's rules: you message first. NEXUS can then reply freely for 24 hours, and the 24 hours
  start again with every message you send.

## Turning it off for good

Set `enabled = false`, or delete the `[whatsapp]` table. Delete the two `.key` files, and the
Meta app too if you like.
