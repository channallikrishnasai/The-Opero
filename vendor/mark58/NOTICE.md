# Mark LVIII (58) — third-party notice

This folder is a copy of **Mark-LVIII** by FatihMakes
(https://github.com/FatihMakes/Mark-LVIII), taken at commit 87ae1c6
(5 Dec 2026), used with the author's permission.

Licence: Creative Commons Attribution-NonCommercial 4.0 International
(CC BY-NC 4.0). See LICENSE in this folder. Non-commercial use only.

OPERO is not used commercially. Changes to these files, if any, are noted in
the git history of this repository.

## Changes made in OPERO

- `dashboard/server.py` `_ensure_network_access`: undefined `port` on Linux/macOS fixed; each port is now handled separately there (Windows path unchanged). This fixed 9 undefined-name errors that fail OPERO CI.
