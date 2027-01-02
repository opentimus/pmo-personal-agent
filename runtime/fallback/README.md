# Offline stand-ins

Modules here keep a stripped-down tree runnable with the cloud features switched off. They
are the lowest priority entries on the module search path (`runtime/ext.py`), so they are
only imported when a module of the same name is absent from an overlay directory and from
`skills/timus-app-data/scripts`. The shipped tree carries the real implementations, so a
plain checkout and an overlay install behave the same; these stand-ins exist for minimal
exports that drop the gateway modules.

| module | offline behaviour |
| --- | --- |
| `remote_config` | stores no base URL or token; `available()` and `configured` stay false |
| `build_cred` | reads only the caller's `API_BASE_URL` / `CLIENT_TOKEN`; writing raises |
| `sync_engine` | `enabled()` false; pull and push return the disabled summary; local queue readable |
| `timus_api` | reads the local store only; anything needing the gateway raises; row helpers (`text`, `get_field`) and the proxy-less `OPENER` stay |
| `csp_relay` | forwards nothing; raises `RelayUnavailable` |

Rules for both sides of the boundary:

- Keep the signatures and return shapes identical to the shipped modules of the same
  name. The runtime imports them as flat modules and does not branch on which build it is.
- Never raise from a status or settings call. Unavailability is reported as data
  (`enabled: false`, `remote: false`), and only an actual attempt raises.
- Add a module here only together with the shipped implementation that replaces it;
  otherwise a stripped tree silently drifts from the full one.
