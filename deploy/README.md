# Deploying to Fly.io

One small machine in Chicago, a 1 GB disk for the data, Google sign-in in
front of everything. About $5 to 7 a month on Fly, plus API use.

## What runs where

- **The container** (`Dockerfile`, `deploy/start.sh`): the web app, with the
  hourly Garmin sync running inside it. On first start it backfills a year of
  data, which takes about 35 minutes; the page says so until it's done.
- **The disk** (`/data`): raw Garmin files, the warehouse, the sync log, and
  the Garmin session tokens.
- **Fly secrets**: the Anthropic API key, the Google sign-in client, the one
  allowed Google account, a random session secret, the Garmin tokens and the
  private coach notes. None of them are in this repository.

## First deploy

1. **Install the Fly command-line tool and sign in** (in PowerShell):

   ```powershell
   iwr https://fly.io/install.ps1 -useb | iex
   fly auth login
   ```

2. **Create the app and its disk.** The app is `tri-trainer`, so the web
   address is `https://tri-trainer.fly.dev` (set in `fly.toml`).

   ```powershell
   fly apps create tri-trainer
   fly volumes create tip_data --app tri-trainer --region ord --size 1
   ```

3. **Create the Google sign-in client** at console.cloud.google.com:
   - Create a project.
   - Google Auth Platform → set up the consent screen: app name, your email,
     audience **External**. Leave it in **Testing** and add your own Google
     account under **Test users**.
   - Clients → Create client → **Web application**. Under **Authorized
     redirect URIs** add `https://tri-trainer.fly.dev/auth/callback`.
   - Keep the client ID and client secret for the next step.

4. **Set the secrets** (you run this; it never prints them):

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\deploy\set-secrets.ps1 -App tri-trainer
   ```

   (Windows blocks scripts by default; `-ExecutionPolicy Bypass` allows this
   one run without changing the system setting.)

5. **Deploy:**

   ```powershell
   fly deploy
   ```

6. **On your phone**, open `https://tri-trainer.fly.dev`, sign in with Google, then
   use the browser's **Add to Home Screen**. It opens full-screen like an app.

## Later

- **Redeploy after a code change:** `fly deploy`.
- **Logs:** `fly logs`.
- **Garmin session expired** (sync failures in the logs): run
  `python garmin_login.py` on your PC, then `.\deploy\set-secrets.ps1` again
  and `fly deploy`.
- **New API key or changed coach notes:** same as above.
