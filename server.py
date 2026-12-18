"""Loopback Scope Ledger, plus offline inspection and non-clobbering copy restore."""
from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from scope_disk import DiskError, WorkspaceDisk, read_candidate
from scope_export import MAX_BACKUP_BYTES, decode_backup, encode_backup
from scope_math import ScopeError
from scope_store import Rejected, ScopeStore, inspect_summary, validate_state

APP_DIR = Path(__file__).resolve().parent
MAX_REQUEST_BYTES = 512 * 1024
MAX_ASSET_BYTES = 2 * 1024 * 1024
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
STATIC = {
    "/": ("assets/index.html", "text/html; charset=utf-8"),
    "/assets/style.css": ("assets/style.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("assets/app.js", "text/javascript; charset=utf-8"),
    "/assets/mark.svg": ("assets/mark.svg", "image/svg+xml"),
    "/README.md": ("README.md", "text/plain; charset=utf-8"),
}
READ = {"GET", "HEAD"}
API = {
    "/api/state": READ,
    "/api/baseline": {"PUT"},
    "/api/freeze": {"POST"},
    "/api/changes": {"POST"},
    "/api/decision": {"POST"},
    "/api/decision/preview": {"POST"},
    "/api/history/compare": {"POST"},
    "/api/scope/current": {"POST"},
    "/api/export.md": READ,
    "/api/backup": READ,
}


class HTTPError(Exception):
    def __init__(self, status, code, message, headers=None):
        super().__init__(message)
        self.status, self.code, self.headers = status, code, headers


def strict_object(rows):
    result = {}
    for key, value in rows:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def no_constant(_):
    raise ValueError("Invalid JSON number")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store):
        self.store = store
        super().__init__(address, Handler)

    def get_request(self):
        connection, peer = super().get_request()
        connection.settimeout(8)
        return connection, peer

    def server_close(self):
        super().server_close()
        self.store.close()

    def handle_error(self, _request, _client_address):
        print("Локальная операция прервана.", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "ScopeLedger"
    sys_version = ""

    def log_message(self, _format, *_args):
        return

    def _send(self, status, body, mime, headers=None):
        self.send_response(status)
        for key, value in {
            "Content-Type": mime, "Content-Length": str(len(body)), "Cache-Control": "no-store",
            "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()", "Connection": "close",
            **(headers or {}),
        }.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, data, headers=None):
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8", headers)

    def _attachment(self, text, mime, filename):
        self._send(200, text.encode("utf-8"), mime, {"Content-Disposition": f'attachment; filename="{filename}"'})

    def send_error(self, code, message=None, explain=None):
        if code == HTTPStatus.NOT_IMPLEMENTED:
            code = HTTPStatus.METHOD_NOT_ALLOWED
        self._json(code, {"error": "http", "message": "HTTP-запрос не поддерживается."})

    def _check_origin(self):
        port = self.server.server_port
        possible = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            possible |= {"127.0.0.1", "localhost"}
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0].lower() not in possible:
            raise HTTPError(403, "origin", "Адрес не относится к локальному редактору.")
        origins = self.headers.get_all("Origin", [])
        if origins and (len(origins) != 1 or origins[0].lower() != f"http://{hosts[0].lower()}"):
            raise HTTPError(403, "origin", "Запрос пришёл с другого сайта.")
        sources = self.headers.get_all("Sec-Fetch-Site", [])
        if sources and (len(sources) != 1 or sources[0] not in {"none", "same-origin"}):
            raise HTTPError(403, "origin", "Запрос пришёл с другого сайта.")

    def _read_json(self, keys, optional=frozenset()):
        if self.headers.get_all("Transfer-Encoding"):
            raise HTTPError(400, "invalid", "Потоковая передача не поддерживается.")
        lengths = self.headers.get_all("Content-Length", [])
        if not lengths:
            raise HTTPError(411, "length", "Не указан размер запроса.")
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            raise HTTPError(400, "invalid", "Размер запроса некорректен.")
        length = int(lengths[0])
        if length > MAX_REQUEST_BYTES:
            raise HTTPError(413, "too-large", "Запрос превышает допустимый размер.")
        types = self.headers.get_all("Content-Type", [])
        if len(types) != 1 or self.headers.get_content_type() != "application/json":
            raise HTTPError(415, "media", "Ожидается запрос в формате application/json.")
        if self.headers.get_content_charset() not in (None, "utf-8"):
            raise HTTPError(415, "media", "Ожидается текст UTF-8.")
        try:
            raw = self.rfile.read(length)
        except TimeoutError as exc:
            raise HTTPError(408, "timeout", "Не удалось дочитать запрос вовремя.") from exc
        try:
            if len(raw) != length:
                raise ValueError("Incomplete JSON body")
            decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=strict_object, parse_constant=no_constant)
        except (ValueError, RecursionError) as exc:
            raise HTTPError(400, "invalid", "Не удалось прочитать JSON запроса.") from exc
        if not isinstance(decoded, dict) or not keys <= decoded.keys() <= keys | optional:
            raise HTTPError(400, "invalid", "В запросе отсутствуют обязательные поля или переданы лишние.")
        return decoded

    def _static(self, route):
        name, mime = STATIC[route]
        try:
            asset = (APP_DIR / name).resolve()
            if not asset.is_relative_to(APP_DIR):
                raise HTTPError(404, "not-found", "Файл интерфейса не найден.")
            with asset.open("rb") as source:
                body = source.read(MAX_ASSET_BYTES + 1)
        except FileNotFoundError as exc:
            raise HTTPError(404, "not-found", "Файл интерфейса не найден.") from exc
        except (OSError, RuntimeError) as exc:
            raise HTTPError(503, "storage", "Не удалось открыть интерфейс.") from exc
        if len(body) > MAX_ASSET_BYTES:
            raise HTTPError(503, "storage", "Файл интерфейса превышает допустимый размер.")
        self._send(200, body, mime)

    def _route(self):
        self._check_origin()
        try:
            parts = urlsplit(self.path)
        except ValueError as exc:
            raise HTTPError(400, "invalid", "Некорректный адрес запроса.") from exc
        if parts.scheme or parts.netloc or parts.fragment or parts.query:
            raise HTTPError(400, "invalid", "Некорректный адрес запроса.")
        route = parts.path
        allowed = READ if route in STATIC else API.get(route)
        if not allowed:
            raise HTTPError(404, "not-found", "Страница не найдена.")
        if self.command not in allowed:
            raise HTTPError(405, "method", "Метод не поддерживается.", {"Allow": ", ".join(sorted(allowed))})
        if route in STATIC:
            return self._static(route)
        store = self.server.store
        if route == "/api/state":
            self._json(200, store.get())
        elif route == "/api/baseline":
            self._json(200, store.put_baseline(**self._read_json({"revision", "name", "currency", "items"})))
        elif route == "/api/freeze":
            self._json(200, store.freeze(**self._read_json({"revision"})))
        elif route == "/api/changes":
            self._json(200, store.propose(**self._read_json({"revision", "title", "reason", "items"})))
        elif route == "/api/decision":
            self._json(200, store.decide(**self._read_json({"revision", "id", "status"})))
        elif route == "/api/decision/preview":
            self._json(200, store.approval_preview(**self._read_json({"revision", "id"})))
        elif route == "/api/history/compare":
            self._json(200, store.compare_versions(**self._read_json({"revision", "fromRevision", "toRevision"})))
        elif route == "/api/scope/current":
            request = self._read_json({"revision"}, {"format"})
            format_name = request.get("format", "json")
            if not isinstance(format_name, str) or format_name not in {"json", "markdown"}:
                raise ScopeError("Формат должен быть json или markdown.")
            if format_name == "markdown":
                self._attachment(store.current_scope(request["revision"], markdown=True),
                                 "text/markdown; charset=utf-8", "scope-ledger-current-scope.md")
            else:
                self._json(200, store.current_scope(request["revision"]))
        elif route == "/api/export.md":
            self._attachment(store.report(), "text/markdown; charset=utf-8", "scope-ledger-estimate.md")
        elif route == "/api/backup":
            self._attachment(store.backup(), "application/json; charset=utf-8", "scope-ledger-workspace.json")

    def _dispatch(self):
        try:
            try:
                self._route()
            except HTTPError as exc:
                self._json(exc.status, {"error": exc.code, "message": str(exc)}, exc.headers)
            except Rejected as exc:
                self._json(exc.status, {"error": exc.code, "message": str(exc)})
            except ScopeError as exc:
                self._json(400, {"error": "invalid", "message": str(exc)})
            except DiskError as exc:
                self._json(503, {"error": "storage", "message": str(exc)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = _dispatch


def create_server(path, port=8765):
    store = ScopeStore(path)
    try:
        return LocalServer(("127.0.0.1", port), store)
    except BaseException:
        store.close()
        raise


def backup_command(action, argv):
    parser = argparse.ArgumentParser(prog=f"server.py {action}",
                                     description="Откройте/восстановите точную локальную копию без перезаписи.")
    parser.add_argument("file", type=Path)
    if action == "restore-backup":
        parser.add_argument("--db", "--data", dest="db", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        snapshot = decode_backup(read_candidate(args.file, MAX_BACKUP_BYTES), validate_state)
        if action == "restore-backup":
            with WorkspaceDisk(args.db, MAX_BACKUP_BYTES) as file:
                file.load()
                file.write(encode_backup(snapshot).encode("utf-8"), only_new=True)
        print(json.dumps(inspect_summary(snapshot), ensure_ascii=False, indent=2))
    except (DiskError, ScopeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    raw = sys.argv[1:] if argv is None else list(argv)
    if raw and raw[0] in ("inspect-backup", "restore-backup"):
        return backup_command(raw[0], raw[1:])
    parser = argparse.ArgumentParser(description="Локальная смета и журнал изменений Scope Ledger.")
    parser.add_argument("--db", "--data", dest="db", type=Path, required=True, help="Рабочий JSON в вашей папке.")
    parser.add_argument("--port", type=int, default=8765, help="Локальный порт (0 для свободного).")
    args = parser.parse_args(raw)
    if not 0 <= args.port <= 65535:
        parser.error("Порт должен быть числом от 0 до 65535.")
    try:
        with create_server(args.db, args.port) as httpd:
            print(f"Scope Ledger: http://127.0.0.1:{httpd.server_port}", flush=True)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
    except DiskError as exc:
        print(f"Не удалось запустить: {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("Не удалось открыть локальный порт. Попробуйте выбрать другой порт.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
