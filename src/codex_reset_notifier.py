from dataclasses import dataclass
import argparse
import ctypes
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Callable
from urllib import error, parse, request


STATUS_URL = "https://codex-resets.com/api/v1/status"
KEYCHAIN_SERVICE = "com.mars.codex-reset-notifier.pushcut"
KEYCHAIN_ACCOUNT = "webhook-url"
DEFAULT_PROXY = "http://127.0.0.1:1082"
APP_DIR = Path.home() / "Library" / "Application Support" / "CodexResetNotifier"


@dataclass(frozen=True)
class Observation:
    reset_id: str
    summary: str

    def __post_init__(self) -> None:
        if not self.reset_id.strip():
            raise ValueError("reset_id must not be empty")


@dataclass(frozen=True)
class CycleResult:
    status: str


def parse_status(payload: dict) -> Observation:
    try:
        reset = payload["data"]["latest_reset"]
    except (KeyError, TypeError) as error:
        raise ValueError("latest_reset is missing") from error
    if not reset:
        raise ValueError("latest_reset is empty")
    reset_id = reset.get("id")
    if not isinstance(reset_id, str) or not reset_id.strip():
        raise ValueError("latest_reset id is missing")
    reset_type = reset.get("reset_type", "unknown")
    announced_at = reset.get("announced_at", "unknown time")
    date = announced_at[:10] if isinstance(announced_at, str) else "unknown time"
    return Observation(
        reset_id=reset_id,
        summary=f"Codex 重置已确认：{reset_type} · {date}",
    )


def fetch_status(cache_path: Path, proxy_url: str = DEFAULT_PROXY) -> dict:
    cache = _read_json(cache_path) if cache_path.exists() else {}
    headers = {"Accept": "application/json", "User-Agent": "codex-reset-notifier/1.0"}
    if cache.get("etag"):
        headers["If-None-Match"] = cache["etag"]
    opener = request.build_opener(
        request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )
    try:
        response = opener.open(request.Request(STATUS_URL, headers=headers), timeout=20)
        with response:
            payload = json.loads(response.read().decode("utf-8"))
            etag = response.headers.get("ETag")
    except error.HTTPError as exc:
        if exc.code == 304 and cache.get("payload"):
            return cache["payload"]
        raise RuntimeError(f"status API HTTP {exc.code}") from None
    except (error.URLError, TimeoutError, json.JSONDecodeError):
        raise RuntimeError("status API unavailable") from None
    _save_state(cache_path, {"etag": etag, "payload": payload})
    return payload


def send_mac_notification(observation: Observation) -> None:
    script = (
        "on run argv\n"
        "display notification (item 2 of argv) with title (item 1 of argv)\n"
        "end run"
    )
    subprocess.run(
        ["/usr/bin/osascript", "-e", script, "--", "Codex Resets", observation.summary],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )


def _validate_pushcut_url(value: str) -> str:
    value = value.strip()
    parsed = parse.urlparse(value)
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (
        parsed.scheme != "https"
        or parsed.hostname != "api.pushcut.io"
        or port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or not parsed.path.strip("/")
    ):
        raise ValueError("必须是完整的 https://api.pushcut.io/... URL")
    return value


def send_pushcut_notification(observation: Observation) -> None:
    webhook_url = _validate_pushcut_url(_keychain_read())
    req = _build_pushcut_request(webhook_url)
    opener = request.build_opener(
        request.ProxyHandler({"http": DEFAULT_PROXY, "https": DEFAULT_PROXY})
    )
    try:
        with opener.open(req, timeout=20) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"Pushcut HTTP {response.status}")
    except error.HTTPError as exc:
        raise RuntimeError(f"Pushcut HTTP {exc.code}") from None
    except (error.URLError, TimeoutError):
        raise RuntimeError("Pushcut unavailable") from None


def _build_pushcut_request(webhook_url: str) -> request.Request:
    return request.Request(
        webhook_url,
        headers={"User-Agent": "codex-reset-notifier/1.0"},
        method="POST",
    )


def _security_framework():
    security = ctypes.cdll.LoadLibrary(
        "/System/Library/Frameworks/Security.framework/Security"
    )
    security.SecKeychainFindGenericPassword.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    security.SecKeychainAddGenericPassword.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    security.SecKeychainItemModifyAttributesAndData.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    security.SecKeychainItemFreeContent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    return security


def _keychain_read() -> str:
    security = _security_framework()
    service = KEYCHAIN_SERVICE.encode()
    account = KEYCHAIN_ACCOUNT.encode()
    length = ctypes.c_uint32()
    data = ctypes.c_void_p()
    status = security.SecKeychainFindGenericPassword(
        None,
        len(service),
        service,
        len(account),
        account,
        ctypes.byref(length),
        ctypes.byref(data),
        None,
    )
    if status != 0:
        raise RuntimeError("Pushcut webhook is not configured")
    try:
        return ctypes.string_at(data, length.value).decode("utf-8")
    finally:
        security.SecKeychainItemFreeContent(None, data)


def _keychain_write(value: str) -> None:
    security = _security_framework()
    service = KEYCHAIN_SERVICE.encode()
    account = KEYCHAIN_ACCOUNT.encode()
    secret = value.encode("utf-8")
    item = ctypes.c_void_p()
    status = security.SecKeychainFindGenericPassword(
        None,
        len(service),
        service,
        len(account),
        account,
        None,
        None,
        ctypes.byref(item),
    )
    try:
        if status == 0:
            status = security.SecKeychainItemModifyAttributesAndData(
                item, None, len(secret), ctypes.c_char_p(secret)
            )
        elif status == -25300:
            status = security.SecKeychainAddGenericPassword(
                None,
                len(service),
                service,
                len(account),
                account,
                len(secret),
                ctypes.c_char_p(secret),
                None,
            )
    finally:
        if item.value:
            core_foundation = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
            )
            core_foundation.CFRelease.argtypes = [ctypes.c_void_p]
            core_foundation.CFRelease(item)
    if status != 0:
        raise RuntimeError(f"Keychain error {status}")


def configure_pushcut() -> None:
    script = (
        'text returned of (display dialog "粘贴 Pushcut 通知的完整 Webhook URL" '
        'default answer "" with hidden answer buttons {"取消", "存入钥匙串"} '
        'default button "存入钥匙串" cancel button "取消" with title "Codex Reset Notifier")'
    )
    result = subprocess.run(
        ["/usr/bin/osascript", "-e", script],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    _keychain_write(_validate_pushcut_url(result.stdout))


def _read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def run_once(app_dir: Path = APP_DIR) -> CycleResult:
    app_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(app_dir, 0o700)
    lock_path = app_dir / "notifier.lock"
    with lock_path.open("a+", encoding="utf-8") as lock:
        os.chmod(lock_path, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return CycleResult("already-running")
        payload = fetch_status(app_dir / "http-cache.json")
        observation = parse_status(payload)
        return run_cycle(
            observation,
            app_dir / "state.json",
            send_mac_notification,
            send_pushcut_notification,
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Local Codex reset notifier")
    parser.add_argument("--configure-pushcut", action="store_true")
    parser.add_argument("--test-mac", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.configure_pushcut:
            configure_pushcut()
            return 0
        if args.test_mac:
            send_mac_notification(Observation("test", "本地通知器测试成功"))
            return 0
        result = run_once()
        if result.status not in {"unchanged", "seeded", "already-running"}:
            print(result.status)
        return 0
    except subprocess.CalledProcessError:
        print("notification command failed", file=sys.stderr)
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as exc:
        # Never print webhook URLs or response bodies.
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
    return 1


def run_cycle(
    observation: Observation,
    state_path: Path,
    mac_sender: Callable[[Observation], None],
    push_sender: Callable[[Observation], None],
) -> CycleResult:
    state_path = Path(state_path)
    if state_path.exists():
        with state_path.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    else:
        state = None

    if state is None:
        state = {
            "version": 1,
            "last_seen_id": observation.reset_id,
            "summary": observation.summary,
            "pending": None,
        }
        _save_state(state_path, state)
        return CycleResult("seeded")

    pending = state.get("pending")
    if pending:
        delivery_observation = Observation(
            reset_id=pending["event_id"], summary=pending["summary"]
        )
    elif observation.reset_id != state.get("last_seen_id"):
        pending = {
            "event_id": observation.reset_id,
            "summary": observation.summary,
            "mac": True,
            "push": True,
        }
        state.update(
            last_seen_id=observation.reset_id,
            summary=observation.summary,
            pending=pending,
        )
        _save_state(state_path, state)
        delivery_observation = observation
    else:
        return CycleResult("unchanged")

    for channel, sender in (("mac", mac_sender), ("push", push_sender)):
        if not pending.get(channel):
            continue
        try:
            sender(delivery_observation)
        except Exception:
            continue
        pending[channel] = False
        _save_state(state_path, state)

    if pending.get("mac") or pending.get("push"):
        return CycleResult("pending")

    state["pending"] = None
    _save_state(state_path, state)
    return CycleResult("delivered")


def _save_state(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{state_path.name}.", dir=str(state_path.parent)
    )
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, state_path)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


if __name__ == "__main__":
    raise SystemExit(main())
