# Plugins

Plugins are in `server/plugins/`. Settings use the legacy shape, so
imported legacy settings work:

- Global: setting `plugins` = `{"<Name>": {"enable": true, ...config}}`.
- Per alias: capcode `pluginconf` = `{"<Name>": {"enable": true, ...}}`.

## Copies of after plugins

An after plugin (SimpleWebhook to Shell in the table below) can have
copies, for example a second Telegram bot. On the Settings page, click
**+** on the plugin. Each copy has its own settings, its own enable
switch, an optional label, and its own section on each alias page.

- Key: the plugin has its plain name (`Telegram`). A copy has the key
  `<Name>#<n>` (`Telegram#2`), in the global settings and in each alias
  `pluginconf`. The label is stored as `_label` in the copy settings.
- Numbers come from the server (setting `plugins.nextCopy`). A deleted
  number is never used again, so old alias settings cannot enable a new
  copy.
- Delete: tick **Delete** on the copy, then Save. The copy and its
  settings on every alias are removed in the same transaction.
- At most 20 copies per plugin. Copies run after the plugin, in number
  order. Each copy is one more job per page in the plugin queue.
- Before plugins (Filter, RegexReplace, MessageRepeat) have no copies.
- Legacy PagerMon has no copies. Legacy runs any `plugins/<key>.js`, so
  some installs have hand-made copies (`Telegram2.js`). An import keeps
  those settings but warns: this version does not run them. Add a copy
  and enter the settings again. An alias export with `#` keys works in
  this version only; legacy ignores those keys.

## Order and timing

| Stage | Plugins | When |
|-------|---------|------|
| before | Filter, then RegexReplace, then MessageRepeat | In the request, before the message is stored. No network I/O. |
| after | SimpleWebhook, AdvancedWebhook, Gotify, Pushover, Telegram, Discord, Slack, SMTP, Shell | After commit, on a pool of 4 threads. |

- A failing plugin is logged. Other plugins still run, and the message
  is still stored (a bad Filter regex does not drop pages).
- Network timeouts: HTTP 5 s, SMTP 10 s. Shell scripts: 10 s, then the
  script and all its child processes are stopped.
- At most 200 jobs wait in the queue. More are dropped and logged.
- Queued jobs are lost if the server stops (as legacy).

## Plugin notes

| Plugin | Global settings | Per alias | Notes |
|--------|-----------------|-----------|-------|
| Filter | 4 regex rules | — | JS regex syntax is translated (named groups). |
| RegexReplace | regex, replacement | — | First match only, as legacy. `$1`, `$&`, `$<name>` work. |
| MessageRepeat | URL, API key, UUID, only repeat this source, delay | — | Forwards stored messages only. A message with our own UUID is ignored (loop rule). If two servers repeat to each other, set "Only repeat this source" to the identifier of your own reader: pages with a different source, or that another server repeated to you, are not forwarded. If the other server has its own receiver and stores your copy as a duplicate, set "Delay (seconds)" to 2: its own copy is then stored first, and its duplicate filter drops yours. The duplicate message limit on the other server must be larger than the number of pages it stores during the delay (200 is safe). Maximum 30. A page in the delay is lost if the server stops. |
| SimpleWebhook | URL, filter mode, fields | enable | JSON body. |
| AdvancedWebhook | URL, content type, filter mode, template | enable | `/field/` markers. JSON-escaped when the content type has `json`. |
| Gotify | URL, app key | enable, priority | |
| Pushover | app key | enable, user/group key, priority, sound | Priority 2 adds retry 60 / expire 240. |
| Telegram | bot key | enable, chat ID | Markdown characters in the page are escaped. |
| Discord | — | enable, webhook URL | Embed; colour from the alias colour (hex or a basic name). |
| Slack | bot token | enable, channel | `chat.postMessage`; `& < >` escaped. |
| SMTP | server, port, user, password, from, secure, allow invalid cert | enable, recipients | STARTTLS when offered. The certificate is checked unless "allow invalid certificate" is set. |
| Shell | — | enable, script id | `DATA_DIR/scripts/<alias id>.sh`, run with `sh`. |

## Shell scripts

- `$1` address, `$2` message, `$3` JSON of the message. The same JSON
  is on stdin.
- No shell is between the server and the script: message text cannot
  become a command. Quote `"$2"` in your script.
- The script gets only `PATH`, `LANG`, `LC_ALL`, `TZ` and `HOME` from the
  server environment.
- In Docker, run the container with an init process (compose
  `init: true`), so stopped child processes are reaped.

## Secrets

Plugin keys and passwords are stored in the database in the data
directory, as legacy stored them in `config.json`. The server sets the
data directory to mode 0700 when it can. Protect backups of it.
