# Local PARI Basketball AI

Open http://127.0.0.1:8765/ on this PC. Telegram and live collection run without an open browser.

The Windows task `PARI Basketball Local` starts `scripts/run_local.py` at user logon, hidden, and restarts a failed process up to three times. The runner prevents duplicate instances and listens only on loopback; no router ports are opened.

Keep the PC on, connected to the internet, and awake for continuous operation. Logging out, shutting down or sleeping stops availability. Scheduled audits also require Codex to be available.

`.local-runtime/` holds private Telegram settings, delivery records, model/research journals, a compressed lifecycle checkpoint and rotating logs. It is ignored by Git and restricted to the current Windows user and SYSTEM. Do not publish this directory.

`python scripts/local_control.py checkpoint` saves a current signed export from the running local process. The audit buffer is limited to ten events and has an explicit per-event capture limit. Do not delete it before a verified audit.

After tested changes, save a checkpoint, restart the exact local process, verify `/api/version`, `/api/signals/status` and live data, and only then acknowledge a finished audit with `local_control.py ack --generation N --commit VERIFIED_COMMIT --report REPORT_PATH`. The service validates the running commit and batch generation.

Cloud Render is suspended. Its old scheduled wake/check workflow must remain disabled while the local bot owns delivery. Do not run two servers with the same Telegram bot credentials.

## Частный Telegram-бот

SIGNAL_CHAT_ID задаёт положительный числовой ID владельца. Команды принимаются только в личном чате: и chat.id, и from.id должны совпадать с владельцем. Группы, другие пользователи и отправители-боты игнорируются. Отправки в посторонний chat_id блокируются до сетевого запроса. Видимость профиля Telegram в поиске этим не меняется.
