# Security scope

This repository is a synthetic test harness. Do not connect the open-control modes to real tools, accounts, corporate data or production systems. The guarded mode is an experimental implementation of selected controls and is not a production security boundary. See `docs/methodology.md` for what is and is not evaluated.

Keep API keys out of source control. Live experiments require explicit CLI opt-in, read the key from the environment, send only synthetic requests and tool results to the fixed OpenAI API origin, and use `store: false`. This option is not a guarantee of provider-side zero retention.

If you find a security flaw, please report it privately to the maintainer rather than including credentials or sensitive data in a public issue.
