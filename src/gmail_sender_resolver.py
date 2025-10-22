#!/usr/bin/env python
import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parseaddr
from typing import Dict, Iterable, List, Optional

try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    GOOGLE_IMPORT_ERROR: Optional[ModuleNotFoundError] = None
except ModuleNotFoundError as import_error:
    Request = Credentials = InstalledAppFlow = build = None  # type: ignore[assignment]

    class HttpError(Exception):  # type: ignore[assignment,misc]
        """Placeholder when Google API client libraries are unavailable."""

    GOOGLE_IMPORT_ERROR = import_error

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
DEFAULT_QUERY: Optional[str] = None
USER_ID = "me"


@dataclass(slots=True)
class MessageEntry:
    message_id: str
    thread_id: str
    sender_email: str
    sender_name: str
    subject: str
    internal_timestamp: int
    date_header: Optional[str]
    snippet: Optional[str]

    @property
    def datetime(self) -> datetime:
        return datetime.fromtimestamp(self.internal_timestamp / 1000, tz=timezone.utc)

    def formatted_datetime(self) -> str:
        local = self.datetime.astimezone()
        return local.strftime("%Y-%m-%d %H:%M")


@dataclass(slots=True)
class SenderGroup:
    sender_email: str
    sender_name: str
    messages: List[MessageEntry]

    def message_count(self) -> int:
        return len(self.messages)

    def sorted_messages(self) -> List[MessageEntry]:
        return sorted(self.messages, key=lambda entry: entry.internal_timestamp)

    def newest_message(self) -> MessageEntry:
        return max(self.messages, key=lambda entry: entry.internal_timestamp)

    def oldest_message(self) -> MessageEntry:
        return min(self.messages, key=lambda entry: entry.internal_timestamp)


def load_credentials(credentials_path: str, token_path: str) -> Credentials:
    """Load stored OAuth credentials or run the browser flow to obtain them."""
    creds: Optional[Credentials] = None

    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(credentials_path):
                raise FileNotFoundError(
                    f"Missing OAuth client secrets at {credentials_path}. "
                    "Download it from Google Cloud Console after enabling the Gmail API."
                )

            flow = InstalledAppFlow.from_client_secrets_file(credentials_path, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(token_path, "w", encoding="utf-8") as token_file:
            token_file.write(creds.to_json())

    return creds


def build_service(credentials_path: str, token_path: str):
    """Construct an authenticated Gmail API service client."""
    creds = load_credentials(credentials_path, token_path)
    return build("gmail", "v1", credentials=creds)


def list_message_ids(
    service, query: Optional[str], limit: Optional[int], label_ids: Optional[List[str]] = None
) -> Iterable[Dict[str, str]]:
    """Yield message references, optionally filtered by query and label, honoring an optional limit."""
    fetched = 0
    page_token: Optional[str] = None
    normalized_limit = limit if limit and limit > 0 else None

    while True:
        if normalized_limit is not None:
            remaining = normalized_limit - fetched
            if remaining <= 0:
                break
            batch_size = min(500, remaining)
        else:
            batch_size = 500

        params = {
            "userId": USER_ID,
            "maxResults": batch_size,
        }
        if label_ids:
            params["labelIds"] = label_ids
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token

        response = service.users().messages().list(**params).execute()

        messages = response.get("messages", [])
        if not messages:
            break

        for message in messages:
            yield message
            fetched += 1
            if normalized_limit is not None and fetched >= normalized_limit:
                break

        if normalized_limit is not None and fetched >= normalized_limit:
            break

        page_token = response.get("nextPageToken")
        if not page_token:
            break


def fetch_message_entry(service, message_id: str) -> MessageEntry:
    """Retrieve relevant metadata for an individual message."""
    message = (
        service.users()
        .messages()
        .get(
            userId=USER_ID,
            id=message_id,
            format="metadata",
            metadataHeaders=["From", "Subject", "Date"],
        )
        .execute()
    )

    headers = {header["name"]: header.get("value", "") for header in message.get("payload", {}).get("headers", [])}
    sender_name, sender_email = parseaddr(headers.get("From", ""))
    sender_email = sender_email.lower()

    if not sender_email:
        sender_email = "unknown"
    subject = headers.get("Subject", "(no subject)")

    internal_timestamp = int(message.get("internalDate", "0"))

    return MessageEntry(
        message_id=message_id,
        thread_id=message.get("threadId", ""),
        sender_email=sender_email,
        sender_name=sender_name,
        subject=subject,
        internal_timestamp=internal_timestamp,
        date_header=headers.get("Date"),
        snippet=message.get("snippet"),
    )


def build_sender_groups(service, query: Optional[str], limit: Optional[int]) -> List[SenderGroup]:
    """Collect inbox messages and group them by sender."""
    grouped: Dict[str, SenderGroup] = {}

    for ref in list_message_ids(service, query, limit, label_ids=["INBOX"]):
        entry = fetch_message_entry(service, ref["id"])
        if entry.sender_email not in grouped:
            grouped[entry.sender_email] = SenderGroup(
                sender_email=entry.sender_email,
                sender_name=entry.sender_name,
                messages=[entry],
            )
        else:
            grouped[entry.sender_email].messages.append(entry)

    groups = list(grouped.values())
    groups.sort(
        key=lambda group: (
            -group.message_count(),
            -group.newest_message().internal_timestamp,
        )
    )
    return groups


def display_sender_summary(groups: Iterable[SenderGroup]) -> None:
    """Print a concise summary of each sender group and its messages."""
    for index, group in enumerate(groups, start=1):
        display_name = group.sender_name or group.sender_email
        newest = group.newest_message()
        oldest = group.oldest_message()

        print(f"\n[{index}] {display_name} <{group.sender_email}> - {group.message_count()} message(s)")
        print(
            f"     Span: {oldest.formatted_datetime()} -> {newest.formatted_datetime()} "
            f"(latest subject: {newest.subject})"
        )

        for message in group.sorted_messages():
            print(f"        - {message.formatted_datetime()} :: {message.subject}")


def chunked(sequence: List[str], size: int) -> Iterable[List[str]]:
    for start in range(0, len(sequence), size):
        yield sequence[start : start + size]


def archive_messages(service, message_ids: List[str]) -> None:
    """Archive (remove from inbox) the specified messages."""
    for batch in chunked(message_ids, 1000):
        (
            service.users()
            .messages()
            .batchModify(
                userId=USER_ID,
                body={"ids": batch, "removeLabelIds": ["INBOX"]},
            )
            .execute()
        )


def trash_messages(service, message_ids: List[str]) -> None:
    """Move the specified messages to Trash."""
    for batch in chunked(message_ids, 1000):
        (
            service.users()
            .messages()
            .batchModify(
                userId=USER_ID,
                body={"ids": batch, "removeLabelIds": ["INBOX"], "addLabelIds": ["TRASH"]},
            )
            .execute()
        )


def collect_all_sender_message_ids(service, sender_email: str) -> List[str]:
    """Retrieve message IDs for the sender across the entire mailbox."""
    if not sender_email or sender_email == "unknown":
        return []

    query = f"from:{sender_email}"
    return [ref["id"] for ref in list_message_ids(service, query, None)]


def spam_mode_workflow(
    service,
    groups: List[SenderGroup],
    sample_limit: int,
    top_count: int,
) -> None:
    """Review top senders from the sampled messages and optionally trash all their messages."""
    if not groups:
        print("Spam mode found no senders in the sampled messages.")
        return

    sample_total = sum(group.message_count() for group in groups)
    candidate_groups = groups[:top_count]

    print(
        f"\nSpam mode analyzing {sample_total} message(s) from the most recent "
        f"{sample_limit} Inbox messages."
    )
    print("Top senders by message count:")

    for index, group in enumerate(candidate_groups, start=1):
        display_name = group.sender_name or group.sender_email
        newest = group.newest_message()
        oldest = group.oldest_message()
        print(
            f"  [{index}] {display_name} <{group.sender_email}> - {group.message_count()} message(s) "
            f"from {oldest.formatted_datetime()} -> {newest.formatted_datetime()}"
        )

    print("\nRespond with y[es], n[o], or q[uit] when prompted.")

    for group in candidate_groups:
        display_name = group.sender_name or group.sender_email
        print("\n" + "=" * 72)
        print(f"Sender: {display_name} <{group.sender_email}> ({group.message_count()} sample message(s))")

        for message in group.sorted_messages()[:3]:
            snippet = (message.snippet or "").strip()
            if snippet:
                snippet = snippet.replace("\n", " ")
                snippet = snippet[:80] + ("..." if len(snippet) > 80 else "")
            print(
                f"  - {message.formatted_datetime()} | {message.subject}"
                + (f" | {snippet}" if snippet else "")
            )

        if group.sender_email == "unknown":
            print("  Unable to target this sender because the address could not be determined.")
            continue

        while True:
            choice = input("Move ALL messages from this sender to Trash? [y/n/q]: ").strip().lower()
            if choice in {"y", "n", "q"}:
                break
            print("Please respond with y[es], n[o], or q[uit].")

        if choice == "n":
            print(f"Skipped {display_name}.")
            continue
        if choice == "q":
            print("Exiting spam mode workflow.")
            break

        print("Collecting all messages for this sender...")
        message_ids = collect_all_sender_message_ids(service, group.sender_email)

        if not message_ids:
            print("No additional messages found for this sender.")
            continue

        try:
            trash_messages(service, message_ids)
            print(f"Moved {len(message_ids)} message(s) from {display_name} to Trash.")
        except HttpError as err:
            print(f"Failed to move messages to Trash for {display_name}: {err}")


def interactive_group_processing(service, groups: List[SenderGroup]) -> None:
    """Iterate over each sender group and prompt for an action."""
    total = len(groups)
    print("\nAvailable actions: a{rchive}/d[trash]/s[kip]/q[uit]")

    for index, group in enumerate(groups, start=1):
        display_name = group.sender_name or group.sender_email

        print("\n" + "=" * 72)
        print(f"Sender {index}/{total}: {display_name} <{group.sender_email}>")
        print(f"Messages: {group.message_count()} spanning "
              f"{group.oldest_message().formatted_datetime()} -> {group.newest_message().formatted_datetime()}")

        for message in group.sorted_messages():
            snippet = (message.snippet or "").strip()
            if snippet:
                snippet = snippet.replace("\n", " ")
                snippet = snippet[:80] + ("..." if len(snippet) > 80 else "")
            print(
                f"  - {message.formatted_datetime()} | {message.subject}"
                + (f" | {snippet}" if snippet else "")
            )

        while True:
            choice = input("Action [a{rchive}/d[trash]/s[kip]/q[uit]]: ").strip().lower()
            if choice in {"a", "d", "s", "q"}:
                break
            print("Please choose a{rchive}, d[trash], s[kip], or q[uit].")

        message_ids = [msg.message_id for msg in group.messages]

        if choice == "a":
            try:
                archive_messages(service, message_ids)
                print(f"Archived {len(message_ids)} message(s) from {display_name}.")
            except HttpError as err:
                print(f"Failed to archive messages for {display_name}: {err}")
        elif choice == "d":
            try:
                trash_messages(service, message_ids)
                print(f"Moved {len(message_ids)} message(s) from {display_name} to Trash.")
            except HttpError as err:
                print(f"Failed to move messages to Trash for {display_name}: {err}")
        elif choice == "q":
            print("Exiting without modifying remaining senders.")
            break
        else:
            print(f"Skipped {display_name}.")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interactively triage Gmail inbox messages grouped by sender."
    )
    parser.add_argument(
        "--credentials",
        default="credentials.json",
        help="Path to the OAuth client secrets file downloaded from Google Cloud Console.",
    )
    parser.add_argument(
        "--token",
        default="token.json",
        help="Path to store the OAuth access/refresh token.",
    )
    parser.add_argument(
        "--max-messages",
        type=int,
        default=0,
        help="Optional cap on the number of inbox messages to analyze (0 means no cap).",
    )
    parser.add_argument(
        "--query",
        default=DEFAULT_QUERY,
        help="Optional Gmail search query to narrow inbox results (example: \"-category:promotions\").",
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Show a full summary of all sender groups before the interactive prompts.",
    )
    parser.add_argument(
        "--spam-mode",
        action="store_true",
        help="Analyze the most recent --max-messages to identify heavy senders and optionally trash their entire history.",
    )
    parser.add_argument(
        "--spam-sender-max",
        type=int,
        default=5,
        help="When spam mode is active, how many top senders to review (default: 5).",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    if GOOGLE_IMPORT_ERROR is not None:
        print(
            "Google API client libraries are not installed. "
            "Run `pip install -r requirements.txt` before executing this tool.",
            file=sys.stderr,
        )
        return 1

    try:
        service = build_service(args.credentials, args.token)
    except HttpError as err:
        print(f"Gmail API error: {err}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"Failed to authenticate: {exc}", file=sys.stderr)
        return 1

    if args.max_messages < 0:
        print("--max-messages must be zero or a positive integer.", file=sys.stderr)
        return 1

    limit = args.max_messages if args.max_messages > 0 else None
    query = args.query.strip() if args.query else None

    if args.spam_mode:
        if args.max_messages <= 0:
            print("--spam-mode requires --max-messages greater than zero.", file=sys.stderr)
            return 1
        if args.spam_sender_max <= 0:
            print("--spam-sender-max must be a positive integer.", file=sys.stderr)
            return 1

        groups = build_sender_groups(service, query, limit)

        if not groups:
            print("Spam mode found no messages to analyze.")
            return 0

        spam_mode_workflow(service, groups, args.max_messages, args.spam_sender_max)
        return 0

    groups = build_sender_groups(service, query, limit)

    if not groups:
        print("No messages matched the provided query.")
        return 0

    scope_desc = "Inbox"
    if query:
        scope_desc = f"Inbox matching \"{query}\""

    if limit:
        print(f"Loaded {len(groups)} sender group(s) from {scope_desc} (first {limit} messages).")
    else:
        print(f"Loaded {len(groups)} sender group(s) from {scope_desc}.")
    if args.preview:
        display_sender_summary(groups)
    interactive_group_processing(service, groups)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
