"""Direct, bounded HTTPS access to the fixed 511 service-alert endpoint."""

from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import http.client
import json
import os
from queue import Empty, Queue
import re
import socket
import ssl
from threading import Event, Thread, Timer
import time
from urllib.parse import quote, unquote, urlencode, urlsplit

from .feed import ENDPOINT


KEY_NAME = "TRANSITKG_511_API_KEY"
LOCATION = urlsplit(ENDPOINT)


class CredentialError(ValueError):
    pass


def load_key(env_file, name=KEY_NAME):
    """Use process settings first. Read just one named dotenv assignment without evaluation."""
    key = os.environ.get(name)
    if key is None:
        try:
            with env_file.open(encoding="utf-8-sig") as stream:
                matches = []
                for line in stream:
                    assignment = re.match(rf"\s*(?:export\s+)?{re.escape(name)}\s*=(.*)", line)
                    if assignment:
                        matches.append(assignment[1].strip())
        except FileNotFoundError:
            matches = []
        except (OSError, UnicodeError):
            raise CredentialError("CREDENTIAL_CONFIG_UNREADABLE") from None
        if len(matches) > 1:
            raise CredentialError("DUPLICATE_CREDENTIAL_SETTING")
        if matches:
            raw = matches[0]
            if raw.startswith(("'", '"')):
                quoted = re.fullmatch(r"(['\"])([^'\"]*)\1(?:\s+#.*)?", raw)
                if not quoted:
                    raise CredentialError("INVALID_CREDENTIAL_SETTING")
                key = quoted[2]
            else:
                key = re.split(r"\s+#", raw, maxsplit=1)[0].rstrip()
    if not key:
        raise CredentialError("MISSING_CREDENTIAL")
    if not re.fullmatch(r"[\x21-\x7e]+", key) or len(key) > 512:
        raise CredentialError("INVALID_CREDENTIAL_SETTING")
    return key


@dataclass(frozen=True)
class Response:
    outcome: str
    status: int | None = None
    body: bytes | None = None
    bytes_received: int | None = None
    media: str | None = None
    encoding: str | None = None
    retry_after: float | None = None
    transient: bool = False


def retry_delay(value, now):
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit() and len(value) <= 12:
        return int(value)
    if value.isascii() and value.isdigit():
        # A value beyond datetime's range still stops all retries for this run.
        return 253402300799
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is not None:
            return max(0.0, when.timestamp() - now)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


def status_response(status, retry_after):
    if status in (401, 403):
        return Response("AUTHENTICATION_REJECTED", status)
    if 300 <= status < 400:
        return Response("REDIRECT_REJECTED", status)
    if status == 429:
        return Response("RATE_LIMITED", status, retry_after=retry_after, transient=True)
    if status >= 500:
        return Response("SERVER_ERROR", status, retry_after=retry_after, transient=True)
    return Response("UNEXPECTED_HTTP_STATUS", status)


def contains_credential(data, key):
    """Check plain, percent-encoded, JSON-escaped and nested escaped echoes."""
    token = key.encode("ascii")
    if token in data or quote(key, safe="").encode("ascii") in data:
        return True
    text = data.decode("utf-8", errors="replace")
    # Scan the body even when surrounding JSON is invalid. Backslashes and percent
    # escapes can appear together when a provider or intermediary reflects a URL.
    for _ in range(2):
        text = unquote(text)
        text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match[1], 16)), text)
        text = text.replace(r"\/", "/").replace(r'\"', '"').replace(r"\\", "\\")
        if key in text or json.dumps(key, ensure_ascii=True)[1:-1] in text:
            return True
    return False


class Transport:
    def __init__(self, *, monotonic=time.monotonic, wall=time.time):
        self.monotonic, self.wall = monotonic, wall
        self.context = ssl.create_default_context()
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2

    def _dial(self, address, timeout, _source_address=None):
        # A DNS worker can complete late, but never opens a socket or gets a key.
        end = self.monotonic() + timeout
        result = Queue(maxsize=1)

        def resolve():
            try:
                result.put(socket.getaddrinfo(*address, type=socket.SOCK_STREAM))
            except OSError:
                result.put(None)

        Thread(target=resolve, daemon=True).start()
        try:
            addresses = result.get(timeout=timeout)
        except Empty:
            raise TimeoutError from None
        if not addresses:
            raise socket.gaierror
        for family, kind, protocol, _, endpoint in addresses:
            remaining = end - self.monotonic()
            if remaining <= 0:
                raise TimeoutError
            sock = socket.socket(family, kind, protocol)
            try:
                sock.settimeout(remaining)
                sock.connect(endpoint)
                sock.settimeout(max(0.001, end - self.monotonic()))
                return sock
            except OSError:
                sock.close()
        if self.monotonic() >= end:
            raise TimeoutError
        raise ConnectionError

    def request(self, key, settings, deadline):
        left = deadline - self.monotonic()
        if left <= 0:
            return Response("DURATION_LIMIT")
        conn = http.client.HTTPSConnection(LOCATION.hostname, port=443, context=self.context,
                                          timeout=min(left, settings.connect_timeout))
        conn._create_connection = self._dial
        status, received, timer = None, None, None
        expired = Event()
        try:
            conn.connect()
            sock = conn.sock
            left = min(deadline - self.monotonic(), settings.response_timeout)
            if left <= 0:
                return Response("TIMEOUT", transient=True)

            def expire():
                expired.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = Timer(left, expire)
            timer.daemon = True
            sock.settimeout(left)
            timer.start()
            path = LOCATION.path + "?" + urlencode({"api_key": key, "agency": "RG", "format": "json"})
            conn.request("GET", path, headers={"Accept": "application/json", "Accept-Encoding": "identity",
                                                "User-Agent": "TransitKG/phase9"})
            with conn.getresponse() as response:
                status = response.status
                if status != 200:
                    delay = retry_delay(response.getheader("Retry-After"), self.wall()) if status == 429 or status >= 500 else None
                    return status_response(status, delay)
                encoding = (response.getheader("Content-Encoding") or "identity").strip().lower()
                if encoding != "identity":
                    return Response("UNSUPPORTED_CONTENT_ENCODING", status, encoding="other")
                content_type = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
                # Header values are provider-controlled. Only fixed categories are persisted.
                media = {"application/json": "application/json", "text/plain": "text/plain"}.get(content_type, "other" if content_type else "missing")
                headers = response.getheaders()
                transfers = [value.strip().lower() for name, value in headers if name.lower() == "transfer-encoding"]
                if transfers and (transfers != ["chunked"] or not response.chunked):
                    return Response("UNSUPPORTED_TRANSFER_ENCODING", status, media=media, encoding="identity")
                lengths = [value for name, value in headers if name.lower() == "content-length"]
                length = response.length if not response.chunked else None
                if lengths and (len(lengths) != 1 or length is None or length < 0):
                    return Response("INVALID_RESPONSE_LENGTH", status, media=media, encoding="identity")
                if length is not None and length > settings.max_response_bytes:
                    return Response("OVERSIZED_RESPONSE", status, media=media, encoding="identity")
                chunks = bytearray()
                received = 0
                while True:
                    chunk = response.read1(min(65536, settings.max_response_bytes + 1 - len(chunks)))
                    if not chunk:
                        break
                    chunks.extend(chunk)
                    received = len(chunks)
                    if received > settings.max_response_bytes:
                        return Response("OVERSIZED_RESPONSE", status, bytes_received=received, media=media, encoding="identity")
                if expired.is_set():
                    return Response("TIMEOUT", status, bytes_received=received, transient=True)
                if length is not None and length != received:
                    return Response("INCOMPLETE_RESPONSE", status, bytes_received=received, transient=True)
                data = bytes(chunks)
                if contains_credential(data, key):
                    return Response("CREDENTIAL_ECHO_REJECTED", status, bytes_received=received, media=media, encoding="identity")
                outcome = "RECEIVED" if media == "application/json" else "UNEXPECTED_MEDIA_TYPE"
                return Response(outcome, status, data, received, media, "identity")
        except ssl.SSLCertVerificationError:
            return Response("TLS_CERTIFICATE_REJECTED", status)
        except ssl.SSLError:
            return Response("TLS_FAILURE", status)
        except socket.gaierror:
            return Response("DNS_FAILURE", status, transient=True)
        except TimeoutError:
            return Response("TIMEOUT", status, bytes_received=received, transient=True)
        except (OSError, http.client.HTTPException):
            if expired.is_set():
                outcome = "TIMEOUT"
            else:
                outcome = "INCOMPLETE_RESPONSE" if status is not None else "NETWORK_FAILURE"
            return Response(outcome, status, bytes_received=received, transient=True)
        finally:
            if timer is not None:
                timer.cancel()
            conn.close()
