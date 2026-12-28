#!/usr/bin/env python3
"""Prepare text for the Flux MCP, whose message `content` fields hard-cap at 1000 chars.

  flux_msg.py check  <file|->        # char count; exit 1 if over the 950 safety limit
  flux_msg.py body   <flux-prompt.md> # print the prompt body with the ``` fence lines removed (attachment content)

Over-limit sends fail with the misleading error "content: Expected The message itself".
Every failed or junk send that does go through starts a paid Flux run, so check first.
"""
import sys

LIMIT = 950  # API cap is 1000; keep margin for edits made after checking


def read(arg):
    return sys.stdin.read() if arg == "-" else open(arg, encoding="utf-8").read()


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("check", "body"):
        sys.exit(__doc__)
    cmd, arg = sys.argv[1], sys.argv[2]
    text = read(arg)
    if cmd == "check":
        n = len(text.rstrip("\n"))
        ok = n <= LIMIT
        print(f"{n} chars ({'OK' if ok else f'OVER by {n - LIMIT}; move bulk into the attachment'})")
        sys.exit(0 if ok else 1)
    lines = text.splitlines()
    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    print("\n".join(lines))


if __name__ == "__main__":
    main()
