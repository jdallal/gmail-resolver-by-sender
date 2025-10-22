## Gmail Resolver By Sender

Interactively triage your Gmail Inbox by grouping messages per sender and applying bulk actions (archive, move to Trash, skip) to each group.

### Features
- Fetches Gmail Inbox messages (optionally filtered by your query) and groups them by sender.
- Displays each message in chronological order for the sender so you can review subjects and snippets before taking action.
- Lets you archive (remove from Inbox), move to Trash, or skip each sender with quick keyboard inputs.
- Processes the entire Inbox by default; optionally cap how many messages to analyze with `--max-messages`.
- Spam mode surfaces the heaviest senders in a recent sample and lets you trash their entire history in one step.

### Prerequisites
1. **Python 3.10+** installed locally.
2. **Google Cloud project with the Gmail API enabled.**
   - Visit [Google Cloud Console](https://console.cloud.google.com/apis/library/gmail.googleapis.com) and enable the Gmail API.
   - Create OAuth 2.0 credentials for a "Desktop application".
   - Download the `credentials.json` file into this project directory (or provide a path with `--credentials`).

### Setup
```bash
python -m venv .venv
. .venv/Scripts/Activate  # On PowerShell use: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Usage
```bash
python src/gmail_sender_resolver.py \
  --max-messages 300 \
  --query "in:inbox -category:promotions" \
  --preview
```

- `--max-messages`: Optional cap on how many Inbox messages to analyze (`0` means no cap).
- `--query`: Optional Gmail search filter layered on top of the Inbox (example: `"-category:promotions"`).
- `--credentials`: Path to your downloaded OAuth client secret JSON.
- `--token`: Where the script stores your refresh token (`token.json` by default).
- `--preview`: Print all sender groups before starting the interactive prompts.
- `--spam-mode`: Highlight heavy senders from the most recent `--max-messages` and optionally trash their entire mailbox history.
- `--spam-sender-max`: When using `--spam-mode`, limit how many top senders to review (default `5`).

When the script runs the first time, a browser window opens so you can grant access. The generated `token.json` lets the script refresh access silently on subsequent runs.

### Interactive Commands
For each sender, the tool shows all messages chronologically with their subjects and snippets. Respond to the prompt with:
- `a` – archive all messages from the sender (removes the `INBOX` label).
- `d` – move all messages from the sender to Trash.
- `s` – skip the sender for now.
- `q` – quit and leave remaining senders untouched.

### Important Notes
- Messages moved to Trash stay recoverable there until Gmail's retention window (typically 30 days) expires or you manually empty Trash.
- All actions operate on the Inbox label; use `--query` to narrow down which Inbox messages are included.
- Archiving simply removes the `INBOX` label; the messages remain searchable in Gmail.
- You can rerun the tool with different queries or limits to focus on specific segments of your mailbox (newsletters, purchase receipts, etc.).

### Spam Mode
Use spam mode when you want to identify and clear out heavy senders rapidly:

```bash
python src/gmail_sender_resolver.py --max-messages 500 --spam-mode --spam-sender-max 10
```

The tool samples the most recent `--max-messages` Inbox emails, ranks the top senders by volume, and then offers to move *all* messages from those senders to Trash (across the entire mailbox, not just the Inbox sample). This is especially useful for cleaning out high-volume newsletters or promotional campaigns in one go.

Spam mode requires a positive `--max-messages` value; adjust `--spam-sender-max` to review a larger or smaller candidate list.
