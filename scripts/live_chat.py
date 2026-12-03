"""Manual end-to-end check against a real LLM. Makes ONE billed API call.

Usage (needs Anthropic credentials: ANTHROPIC_API_KEY or `ant auth login`):
    uv run python scripts/live_chat.py
    uv run python scripts/live_chat.py --model claude-haiku-5-5
"""

from __future__ import annotations

import argparse
import json

import anthropic

from guard import Guard

PROMPT = (
    "Mera naam Priya hai, Aadhaar 2345 6789 0124, PAN ABCPE1234F, UPI priya@okhdfc. "
    "Bank ka refund 10 din se nahi aaya. Bank ko ek chhota complaint email likh do, "
    "jisme mera PAN aur UPI ho."
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=None, help="default: guard's Anthropic default")
    args = parser.parse_args()

    guard = Guard()
    result = guard.chat(
        [{"role": "user", "content": PROMPT}], anthropic.Anthropic(), model=args.model
    )

    print("=== user typed ===\n" + PROMPT)
    print("\n=== LLM received ===\n" + result.messages_masked[0]["content"])
    print("\n=== LLM wrote (placeholders) ===\n" + result.reply_masked)
    print("\n=== user sees (restored) ===\n" + result.text)
    print("\n=== receipt ===\n" + json.dumps(result.receipt.to_dict()["entities"], indent=2))
    print("restore misses:", result.restore_misses or "none")


if __name__ == "__main__":
    main()
