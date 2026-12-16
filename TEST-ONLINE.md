# Test ActOS for free in your browser (GitHub Codespaces)

This runs ActOS's local brain, task system, and live log on a free cloud computer. You type instead of speaking. Email and calendar work the same way as on your laptop.

1. Create a free account at github.com and a **private** repository called `actos`. Upload all files from this folder, including the hidden `.devcontainer` folder.
2. Click the green **Code** button, then **Codespaces**, then **Create codespace on main**. Setup takes about five minutes.
3. Optional: in the terminal, add your email and calendar:
   ```
   export ACT_IMAP_HOST=imap.gmail.com ACT_IMAP_USER=you@gmail.com ACT_IMAP_PASSWORD="your app password"
   export ACT_CALENDAR_URLS="your private calendar link"
   ```
4. Start ActOS:
   ```
   python app/actos_main.py
   ```
5. Try it:
   - Upload a letter or bill (PDF or photo) into a `Downloads` folder next to `Documents`, wait a minute, and watch the task appear.
   - `I need to renew my passport by next Friday`
   - `next`, then answer `why`, `yes`, `later`, or `done`
   - `what's on my calendar tomorrow`

Stop the codespace when you're done so you don't use up your free hours. It has no graphics card, so answers are slower than on your laptop.
