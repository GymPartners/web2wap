# web2wap

A lightweight self-hosted web-to-WAP converter and search gateway for vintage mobile phones.

**web2wap** fetches modern HTTPS websites on your server, strips scripts and bloat, splits long pages into tiny phone-safe chunks, rewrites links, and serves the right markup automatically:

- **WML 1.1** (`text/vnd.wap.wml`) for classic WAP 1.x phones (Nokia 7110, 6310i, 3330, Ericsson R320, etc.) via Kannel or another WAP gateway.
- **XHTML Mobile Profile 1.0** (`application/vnd.wap.xhtml+xml`) for colour WAP 2.0 phones (Sony Ericsson K750i/W810i, Nokia S40/S60, Samsung D500, Motorola RAZR).
- **Lite HTML** (`text/html`) for early HTML mobile browsers and desktop testing.

## Features

- **URL box + web search** (FrogFind-style): type either a website (`bbc.co.uk`) or search words. Search uses DuckDuckGo HTML first and falls back to Bing HTML when DuckDuckGo answers with a bot check.
- **Automatic format detection** from the phone's `Accept` header, plus `?fmt=wml`, `?fmt=xhtml`, or `?fmt=html` overrides for testing in a normal browser.
- **Small WML deck splitting**: pages are split into ~680-character WML chunks with short 8-character link tokens (`/l/<id>`) so decks stay under vintage Nokia ~1.4 KB memory limits.
- **Reader mode & Full mode**: Reader mode cleans articles (Wikipedia, news, blogs); Full mode keeps navigation menus and all links (Hacker News, directories).
- **Optional tiny image transcoder** (`/img`): resizes photos down to 120x120 JPEG, 64-colour GIF, or genuine 1-bit monochrome **WBMP** (`image/vnd.wap.wbmp`).
- **Built-in SSRF safety**: blocks `localhost`, private LAN ranges, link-local metadata IPs, non-HTTP schemes, redirect hops to private IPs, and oversized downloads.
- **Minimal dependencies**: standard-library Python WSGI app + BeautifulSoup, lxml, Pillow, and Requests. Runs comfortably on a Raspberry Pi.

## Quick start (Python)

```bash
git clone https://github.com/GymPartners/web2wap.git
cd web2wap
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 -m web2wap
```

Open `http://localhost:8080/` in your browser, or preview the WAP outputs directly:

- `http://localhost:8080/?fmt=wml` — WML 1.1 (WAP 1.x)
- `http://localhost:8080/?fmt=xhtml` — XHTML-MP 1.0 (WAP 2.0)
- `http://localhost:8080/?fmt=html` — Lite HTML

For production with Gunicorn (keep `--workers 1` with multiple threads so the in-memory link token cache is shared):

```bash
gunicorn --bind 0.0.0.0:8080 --workers 1 --threads 8 web2wap.wsgi:app
```

## Quick start (Docker)

```bash
docker compose up -d
```

## Using with real WAP 1.x phones (Kannel)

Classic WAP 1.x phones speak WSP/WTP over UDP port `9201` (or `9200`), not raw HTTP. Run [Kannel](https://www.kannel.org/) in front of `web2wap` so Kannel compiles `web2wap`'s WML 1.1 decks into binary WBXML.

See [`examples/kannel.conf`](examples/kannel.conf) for a ready-to-edit Kannel config.

> **Security note:** Always firewall outbound traffic from the `kannel` user so it can only reach `127.0.0.1`. Do not run Kannel as an open gateway to the internet.

## Configuration

Set any of these environment variables before starting `web2wap`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `WEB2WAP_HOST` | `0.0.0.0` | Listen address |
| `WEB2WAP_PORT` | `8080` | Listen port |
| `WEB2WAP_TITLE` | `web2wap` | Site header title |
| `WEB2WAP_TIMEOUT` | `10` | Upstream fetch timeout (seconds) |
| `WEB2WAP_MAX_BYTES` | `2097152` | Max upstream response size (bytes) |
| `WEB2WAP_WML_CHUNK` | `680` | Target characters per WML page |
| `WEB2WAP_HTML_CHUNK` | `4000` | Target characters per XHTML/HTML page |
| `WEB2WAP_IMG_MAX_WIDTH` | `120` | Max transcoded image width (px) |
| `WEB2WAP_IMG_MAX_HEIGHT` | `120` | Max transcoded image height (px) |
| `WEB2WAP_CACHE_TTL` | `300` | Page cache lifetime (seconds) |
| `WEB2WAP_ALLOWED_PORTS` | `80,443` | Comma-separated outbound ports allowed |
| `WEB2WAP_RATE_LIMIT` | `60` | Max requests per minute per client IP (`0` disables) |
| `WEB2WAP_TRUST_PROXY` | `false` | Trust `X-WAP-Network-Client-IP`, `X-Real-IP`, and `X-Script-Name` behind a reverse proxy |
| `WEB2WAP_BASE_PATH` | `` | Optional URL subpath prefix (e.g. `/web`) when hosted under a subpath |
| `WEB2WAP_SEARCH_ENGINES` | `duckduckgo,bing` | Search engines to try, in order (`duckduckgo`, `bing`) |
| `WEB2WAP_ALLOW_PRIVATE` | `false` | Allow fetching private/LAN IPs (`true` only for local dev) |

## Running tests

```bash
python3 -m unittest discover -s tests -v
```

## License

GNU Affero General Public License v3.0 (AGPL-3.0). See [LICENSE](LICENSE).
