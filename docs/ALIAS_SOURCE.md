# Alias source

A PagerMon server can get its aliases from another PagerMon server and
stay up to date. The server that has the list is the **source**. The
server that gets the list is the **subscriber**. Both must run this fork,
in a version that has this feature. A legacy server cannot be either one.

## Set up

1. On the source: Admin, Settings, API Keys. Add a key with the scope
   `aliases`. This key can only read the alias feed.
2. On the subscriber: Admin, Aliases, **Alias Source**. Enter the URL of
   the source, the key and the interval. Save.
3. Select **Sync Now**, or wait. The first check starts in 20 seconds.

The subscriber connects to the source. It needs no open port. Use HTTPS
outside your LAN: with HTTP, the key and the list are not encrypted.

## Who controls what

| Data | Controlled by |
|------|---------------|
| Address, alias, agency, icon, color | The source |
| Filter Alias, plugin settings | The subscriber |
| Local aliases of the subscriber | The subscriber |

The source sends no plugin settings and no filter settings. It sends all
its local aliases, also the ones that it filters.

## What a sync does

| Case | Result |
|------|--------|
| New at the source | Added. It gets the plugin settings and the filter of the local wildcard alias that matched the address before. With no such alias, it has no plugin settings. |
| Changed at the source | Changed |
| Removed at the source | Marked "removed at source". Not deleted. |
| The subscriber has a local alias with the same address | The local alias stays. Select **Use Source** to change it. |
| The source is offline, or the list is empty or incorrect | Nothing changes. The Alias Source page shows the error. |

**Make Local** takes one alias back from the source. **Remove Source**
stops the sync and keeps all aliases as local aliases. The Alias Source
page shows the last changes.

Aliases that come from a source are not sent to other servers. If server
C must have the list of server A, connect C to A, not to a server between
them.

## API

`GET /api/aliasFeed` with the header `apikey` (scope `aliases` or
`admin`). The answer has an `ETag`; send it in `If-None-Match` to get
HTTP 304 when the list did not change.
