"""TodoistClient checked by the HTTP it really sends, against a pretend Todoist on 127.0.0.1.

These tests pin what the client does today, including behaviour that looks wrong (marked "Odd:"), so that a client
in another language can be held to it. They use only the public constructor and methods, the errors raised, and what
the server and the `todoist` fixture recorded. `pretend_todoist` is the one place that knows the client uses
`requests`: a client built on something else needs that replaced, and nothing else here.
"""

import gzip
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, NamedTuple
from unittest.mock import ANY
from urllib.parse import parse_qsl, unquote, urlsplit

import pytest
from hypothesis import given, settings, strategies as st
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from todoist_cli.client import TodoistAPIError, TodoistClient, TodoistNetworkError

TOKEN = "made-up-token"
API = "/api/v1"
FILE = "https://files.todoist.com/notes.txt"


# ---------------------------------------------------------------------------
# The pretend server
# ---------------------------------------------------------------------------

@dataclass
class Reply:
    """One scripted answer. A dict or list body is sent as JSON; text and bytes go as they are, with no type."""

    status: int = 200
    body: Any = b""
    headers: dict = field(default_factory=dict)

    def encoded(self) -> tuple[dict, bytes]:
        if isinstance(self.body, (dict, list)):
            content, kind = json.dumps(self.body).encode(), {"Content-Type": "application/json"}
        else:
            content, kind = self.body.encode() if isinstance(self.body, str) else self.body, {}
        length = {} if self.status == 204 else {"Content-Length": str(len(content))}
        return {**kind, **length, **self.headers}, content


HANG_UP = object()  # close the connection without answering
STALL = object()  # say nothing until the test ends


@dataclass
class Request:
    """One request as it arrived. `Host` is the host the client chose, before it was sent to 127.0.0.1."""

    method: str
    target: str  # path and query, exactly as sent
    headers: Any
    body: bytes

    @property
    def path(self) -> str:
        return urlsplit(self.target).path

    @property
    def query(self) -> list[tuple[str, str]]:
        return parse_qsl(urlsplit(self.target).query, keep_blank_values=True)

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def authorization(self) -> list[str]:
        return self.headers.get_all("Authorization", [])


class PretendServer(ThreadingHTTPServer):
    """Records every request and answers from a script, in order. A script entry is a Reply, HANG_UP, STALL, or a
    function from the Request to one of those."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.script: deque = deque()
        self.requests: list[Request] = []
        self.problems: list[str] = []
        self.ending = threading.Event()

    def answer(self, request: Request) -> Any:
        self.requests.append(request)
        if not self.script:
            self.problems.append(f"unscripted request: {request.method} {request.target}")
            # Not a 5xx or a hang-up: the client would try those again.
            return Reply(418, "unscripted request")
        entry = self.script.popleft()
        return entry(request) if callable(entry) else entry

    def handle_error(self, request, client_address):
        self.problems.append(f"the pretend server failed: {sys.exc_info()[1]!r}")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keeps connections open, as Todoist does

    def _handle(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        reply = self.server.answer(Request(self.command, self.path, self.headers, body))
        if reply is STALL:
            self.server.ending.wait()
        if reply is STALL or reply is HANG_UP:
            self.close_connection = True
            return
        headers, content = reply.encoded()
        self.send_response(reply.status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)
        if int(headers.get("Content-Length", 0)) > len(content):
            self.close_connection = True  # a reply cut off part way

    do_GET = do_POST = do_DELETE = _handle

    def log_message(self, *args):
        pass


# ---------------------------------------------------------------------------
# Pointing the client at it
# ---------------------------------------------------------------------------

def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"


class PretendTodoist:
    """What a test gets: the client, the server's script and records, and the waits the client asked for."""

    def __init__(self, server: PretendServer):
        self.client: TodoistClient
        self.server = server
        self.address = server.server_address
        self.origins = {"https://api.todoist.com", "https://files.todoist.com"}
        self.read_timeout = 5.0  # what the socket really gets; only a stalled reply waits for it
        self.timeouts: list = []  # (connect, read) the client asked for, one per request it made, retries not counted
        self.retry_afters: list = []  # seconds of Retry-After obeyed, one per retry that had the header
        self.refused_connections = 0

    def reply(self, *entries) -> None:
        self.server.script.extend(entries)

    def serve(self, *origins: str) -> None:
        """Also answer for these, e.g. "https://cdn.example". Any other address is an AssertionError."""
        self.origins.update(origins)

    @property
    def requests(self) -> list[Request]:
        return self.server.requests

    def request(self) -> Request:
        """The only request made."""
        (only,) = self.requests
        return only

    def wait_for_requests(self, count: int) -> list[Request]:
        """For a client that gave up waiting: the server may not have read its last request yet."""
        give_up = time.monotonic() + 5
        while len(self.requests) < count and time.monotonic() < give_up:
            time.sleep(0.01)
        return self.requests

    def check(self) -> None:
        problems = list(self.server.problems)
        if self.server.script:
            problems.append(f"{len(self.server.script)} scripted replies were never asked for")
        assert not problems, "; ".join(problems)


def _use_the_pretend_server(todoist: PretendTodoist, patch: pytest.MonkeyPatch) -> None:
    """Send what `requests` would put on the network to the pretend server instead.

    It replaces the library's own HTTPAdapter.send. The client's adapter is a subclass that fills in the default
    timeout and then calls that, so the real adapter still runs with its real retry settings, and plain http:// (only
    reached by a redirect) still gets the library's adapter: no retries and no default timeout.
    """
    real_send = HTTPAdapter.send
    real_connect = socket.socket.connect

    def send(adapter, request, **kwargs):
        origin = _origin(request.url)
        # Not a requests exception: the client would report one as a TodoistNetworkError.
        assert origin in todoist.origins, f"the client called {request.url}, which this test doesn't serve"
        todoist.timeouts.append(kwargs.get("timeout"))
        kwargs["timeout"] = (5, todoist.read_timeout)
        local = request.copy()
        host, port = todoist.address
        local.url = f"http://{host}:{port}{request.path_url}"
        local.headers["Host"] = urlsplit(origin).netloc
        response = real_send(adapter, local, **kwargs)
        # Redirects, and whether they keep the token, are decided from these.
        response.url, response.request = request.url, request
        return response

    def sleep(retry, response=None):
        seconds = retry.get_retry_after(response) if response else None
        if seconds is not None:
            todoist.retry_afters.append(seconds)

    def connect(sock, address):
        try:
            return real_connect(sock, address)
        except ConnectionRefusedError:
            todoist.refused_connections += 1
            raise

    patch.setattr(HTTPAdapter, "send", send)
    patch.setattr(Retry, "sleep", sleep)
    patch.setattr(socket.socket, "connect", connect)
    for name in [name for name in os.environ if name.lower().endswith("_proxy")]:
        patch.delenv(name)
    patch.setenv("NO_PROXY", "*")  # or the Mac's own proxy settings are used
    patch.setenv("NETRC", os.devnull)


@contextmanager
def pretend_todoist(token: str = TOKEN):
    server = PretendServer()
    todoist = PretendTodoist(server)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.005}, daemon=True)
    thread.start()
    with pytest.MonkeyPatch.context() as patch:
        _use_the_pretend_server(todoist, patch)
        todoist.client = TodoistClient(token)
        session = todoist.client._session
        adapter = session.get_adapter("https://api.todoist.com")
        adapter.max_retries = adapter.max_retries.new(backoff_factor=0)
        try:
            yield todoist
        finally:
            session.close()
            server.ending.set()
            server.shutdown()
            server.server_close()
            thread.join()
    todoist.check()


@pytest.fixture
def todoist():
    with pretend_todoist() as pretend:
        yield pretend


@pytest.fixture
def offline(todoist):
    """Nothing is listening where the client connects."""
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        todoist.address = closed.getsockname()
    # Closed by now: macOS ignores a connection to a port that is held but not listening, rather than refusing it.
    return todoist


class TestThePretendServer:
    def test_an_unscripted_request_fails_the_test(self):
        with pytest.raises(AssertionError, match="unscripted request: GET /api/v1/tasks/7"):
            with pretend_todoist() as todoist:
                with pytest.raises(TodoistAPIError):
                    todoist.client.get_task("7")
                assert len(todoist.requests) == 1

    def test_an_unused_reply_fails_the_test(self):
        with pytest.raises(AssertionError, match="1 scripted replies were never asked for"):
            with pretend_todoist() as todoist:
                todoist.reply(Reply())

    def test_a_script_that_breaks_fails_the_test(self):
        with pytest.raises(AssertionError, match="the pretend server failed: KeyError"):
            with pretend_todoist() as todoist:
                todoist.reply(lambda request: {}["missing"])
                with pytest.raises(TodoistNetworkError):
                    todoist.client.close_task("7")

    def test_an_address_the_test_does_not_serve_is_not_a_network_error(self, todoist):
        with pytest.raises(AssertionError, match="doesn't serve"):
            todoist.client.fetch_attachment_text("https://elsewhere.example/notes.txt")
        assert todoist.requests == []


# ---------------------------------------------------------------------------
# What each method sends
# ---------------------------------------------------------------------------

NO_BODY = object()


class Call(NamedTuple):
    """A call to a public method, and the request it should make."""

    name: str
    args: tuple
    method: str
    path: str
    query: dict = {}
    sent: Any = NO_BODY
    kwargs: dict = {}

    def on(self, client: TodoistClient) -> Any:
        return getattr(client, self.name)(*self.args, **self.kwargs)

    def check(self, request: Request, **more_query: str) -> None:
        assert (request.method, request.path) == (self.method, API + self.path)
        assert sorted(request.query) == sorted({**self.query, **more_query}.items())
        assert request.authorization == [f"Bearer {TOKEN}"]
        assert request.headers.get_all("Host") == ["api.todoist.com"]
        if self.sent is NO_BODY:
            assert request.body == b""
            assert "Content-Type" not in request.headers
        else:
            assert request.json == self.sent
            assert request.headers["Content-Type"] == "application/json"


def each(calls):
    return pytest.mark.parametrize("call", calls, ids=lambda call: call.name)


TASK_LISTS = [
    Call("get_open_tasks_by_label", ("home & garden",), "GET", "/tasks", {"label": "home & garden"}),
    Call("get_open_tasks_by_filter", ("(due: today | p1) & #Café",), "GET", "/tasks/filter",
         {"query": "(due: today | p1) & #Café"}),
    Call("get_all_open_tasks", (), "GET", "/tasks"),
    Call("get_project_tasks", ("p1",), "GET", "/tasks", {"project_id": "p1"}),
]
OTHER_LISTS = [
    Call("get_projects", (), "GET", "/projects"),
    Call("get_sections", (), "GET", "/sections"),
    Call("get_sections", ("p1",), "GET", "/sections", {"project_id": "p1"}),
    Call("get_labels", (), "GET", "/labels"),
]
LISTS = TASK_LISTS + OTHER_LISTS

COMMENTS = Call("get_task_comments", ("7",), "GET", "/comments", {"task_id": "7"})
GET_TASK = Call("get_task", ("7",), "GET", "/tasks/7")
CLOSE_TASK = Call("close_task", ("7",), "POST", "/tasks/7/close")
DELETE_COMMENT = Call("delete_comment", ("c1",), "DELETE", "/comments/c1")
RESCHEDULE = Call(
    "reschedule_recurring", ("7", "2027-02-01", "every mon"), "POST", "/sync",
    sent={"commands": [{
        "type": "item_update",
        "uuid": ANY,
        "args": {"id": "7", "due": {"date": "2027-02-01", "string": "every mon", "is_recurring": True}},
    }]},
)


def create(sent, **kwargs):
    return Call("create_task", ("Buy milk",), "POST", "/tasks", sent={"content": "Buy milk", **sent}, kwargs=kwargs)


def update(sent, **kwargs):
    return Call("update_task", ("7",), "POST", "/tasks/7", sent=sent, kwargs=kwargs)


def move(sent):
    return Call("move_task", ("7",), "POST", "/tasks/7/move", sent=sent, kwargs=sent)


# These arguments go out under their own names.
SAME_NAME = {"description": "2%", "labels": ["a", "b"], "due_string": "every mon", "deadline_date": "2027-03-01",
             "priority": 4}
EMPTY = {"description": "", "labels": [], "due_string": "", "priority": 0}
NO_TIME = {"duration": 0, "duration_unit": "minute"}

WRITES = [
    Call("create_project", ("Música",), "POST", "/projects", sent={"name": "Música"}),
    Call("add_comment", ("7", "**hi**\n"), "POST", "/comments", sent={"task_id": "7", "content": "**hi**\n"}),
    Call("update_comment", ("c1", "new"), "POST", "/comments/c1", sent={"content": "new"}),
    move({"section_id": "s1"}),
    create({}),
    update({"content": "New"}, content="New"),
]
# Arguments left out are not sent at all. Empty ones are.
FIELD_VARIANTS = [
    move({"project_id": "p1"}),
    move({"parent_id": "8"}),
    move({"project_id": "p1", "section_id": "s1", "parent_id": "8"}),  # Odd: more than one target is not refused.
    create({**SAME_NAME, "project_id": "p1", "duration": 90, "duration_unit": "minute"},
           **SAME_NAME, project_id="p1", duration_minutes=90),
    create({**EMPTY, **NO_TIME}, **EMPTY, duration_minutes=0),
    update({}),
    update({**SAME_NAME, "content": "New", "duration": 90, "duration_unit": "minute"},
           **SAME_NAME, content="New", duration_minutes=90),
    update({"due_date": "2027-02-01"}, due_date="2027-02-01"),
    update({**EMPTY, **NO_TIME}, **EMPTY, duration_minutes=0),
    update({"deadline_date": None}, clear_deadline=True),  # the only null ever sent
    update({"priority": 2, "deadline_date": None}, priority=2, clear_deadline=True),
]

READS_JSON = [*LISTS, COMMENTS, GET_TASK, *WRITES, RESCHEDULE]
ALL_API_CALLS = [*READS_JSON, CLOSE_TASK, DELETE_COMMENT]
POSTS = [call for call in ALL_API_CALLS if call.method == "POST"]


def test_every_public_method_is_called_here():
    public = {name for name in vars(TodoistClient) if not name.startswith("_") and name != "BASE_URL"}
    assert public == {call.name for call in ALL_API_CALLS} | {"fetch_attachment_text"}


class TestRequests:
    @each([GET_TASK, *WRITES, *FIELD_VARIANTS])
    def test_an_object_is_returned_as_it_came(self, todoist, call):
        answer = {"id": "7", "content": "Café", "due": None}
        todoist.reply(Reply(200, answer))
        assert call.on(todoist.client) == answer
        call.check(todoist.request())

    @each([CLOSE_TASK, DELETE_COMMENT])
    @pytest.mark.parametrize("reply", [Reply(204), Reply(200, "not JSON")], ids=["empty", "text"])
    def test_nothing_is_returned_and_the_body_is_not_read(self, todoist, call, reply):
        todoist.reply(reply)
        assert call.on(todoist.client) is None
        call.check(todoist.request())

    @pytest.mark.parametrize("reply", [Reply(204), Reply(200), Reply(200, "moved")], ids=["204", "empty", "text"])
    def test_a_move_allows_an_answer_with_no_json(self, todoist, reply):
        todoist.reply(reply)
        assert todoist.client.move_task("7", section_id="s1") == {}
        move({"section_id": "s1"}).check(todoist.request())

    @each([call for call in READS_JSON if call.name != "move_task"])
    @pytest.mark.parametrize("body", ["", "<html>"], ids=["empty", "html"])
    def test_any_other_answer_with_no_json_escapes_as_a_decode_error(self, todoist, call, body):
        """Odd: a ValueError, not a TodoistAPIError, and for a write the change was already made."""
        todoist.reply(Reply(200, body))
        with pytest.raises(ValueError):
            call.on(todoist.client)
        call.check(todoist.request())

    @pytest.mark.parametrize("error, call", [
        (TodoistAPIError, lambda client: client.move_task("7")),
        (ValueError, lambda client: client.update_task("7", due_string="today", due_date="2027-02-01")),
        (ValueError, lambda client: client.update_task("7", deadline_date="2027-02-01", clear_deadline=True)),
    ], ids=["move nowhere", "two due dates", "set and clear the deadline"])
    def test_a_caller_error_sends_nothing(self, todoist, error, call):
        with pytest.raises(error) as raised:
            call(todoist.client)
        assert type(raised.value) is error
        assert todoist.requests == []

    @pytest.mark.parametrize("call, target", [
        (lambda client, odd: client.delete_comment(odd), "/comments/..%2Fprojects%2F9%3Fx%3D1"),
        (lambda client, odd: client.get_task(odd), "/projects/9?x=1"),
        (lambda client, odd: client.close_task(odd), "/projects/9?x=1/close"),
        (lambda client, odd: client.update_task(odd, content="x"), "/projects/9?x=1"),
        (lambda client, odd: client.move_task(odd, project_id="p"), "/projects/9?x=1/move"),
        (lambda client, odd: client.update_comment(odd, "x"), "/projects/9?x=1"),
    ], ids=["delete_comment", "get_task", "close_task", "update_task", "move_task", "update_comment"])
    def test_only_delete_comment_quotes_its_id(self, todoist, call, target):
        """Odd: any other method given this ID calls something else."""
        todoist.reply(Reply(200, {}))
        call(todoist.client, "../projects/9?x=1")
        assert todoist.request().target == API + target

    @pytest.mark.parametrize("comment_id, target", [(".", "/comments/"), ("..", "/")])
    def test_quoting_does_not_stop_an_id_of_only_dots(self, todoist, comment_id, target):
        """Odd: quoting leaves dots alone, so these reach the address above the comment."""
        todoist.reply(Reply(204))
        todoist.client.delete_comment(comment_id)
        assert todoist.request().target == API + target

    def test_a_cookie_is_kept_for_the_next_request(self, todoist):
        todoist.reply(Reply(200, {}, {"Set-Cookie": "seen=1; Path=/; Secure"}), Reply(200, {}))
        todoist.client.get_task("7")
        todoist.client.get_task("7")
        assert [request.headers["Cookie"] for request in todoist.requests] == [None, "seen=1"]

    def test_a_compressed_answer_is_read(self, todoist):
        body = gzip.compress(b'{"id": "7"}')
        todoist.reply(Reply(200, body, {"Content-Encoding": "gzip"}))
        assert todoist.client.get_task("7") == {"id": "7"}
        assert "gzip" in todoist.request().headers["Accept-Encoding"]

    def test_a_token_that_cannot_be_a_header_looks_like_a_network_error(self):
        """Odd: a job that skips a run on TodoistNetworkError would skip every run."""
        with pretend_todoist(token="made\nup") as todoist:
            with pytest.raises(TodoistNetworkError):
                todoist.client.get_task("7")
            assert todoist.requests == []


class TestAnyText:
    """Whatever the text, it arrives as it was given."""

    @settings(max_examples=50)
    @given(text=st.text())
    def test_in_a_query_and_a_body(self, text):
        with pretend_todoist() as todoist:
            todoist.reply(Reply(200, []), Reply(200, {}))
            todoist.client.get_open_tasks_by_filter(text)
            todoist.client.add_comment(text, text)
            read, written = todoist.requests
        assert read.query == [("query", text)]
        assert written.json == {"task_id": text, "content": text}

    @settings(max_examples=50)
    @given(comment_id=st.text(alphabet=st.sampled_from("./%?#&2Fe é\n") | st.characters(codec="utf-8"))
           .filter(lambda text: text not in (".", "..")))
    def test_in_the_id_of_a_deleted_comment(self, comment_id):
        with pretend_todoist() as todoist:
            todoist.reply(Reply(204))
            todoist.client.delete_comment(comment_id)
            target = todoist.request().target
        start, _, last = target.rpartition("/")
        assert (start, unquote(last)) == (f"{API}/comments", comment_id)


class TestLists:
    @each(LISTS)
    def test_every_page_is_read_and_joined(self, todoist, call):
        first, done, last = {"id": "1"}, {"id": "2", "is_completed": True}, {"id": "3", "is_completed": False}
        todoist.reply(
            Reply(200, {"results": [first, done], "next_cursor": "a+b/=&"}),
            Reply(200, {"results": [], "next_cursor": "é 2"}),  # an empty page is not the end
            Reply(200, {"results": [last], "next_cursor": None}),
        )
        assert call.on(todoist.client) == ([first, last] if call in TASK_LISTS else [first, done, last])
        start, second, third = todoist.requests
        call.check(start)
        call.check(second, cursor="a+b/=&")
        call.check(third, cursor="é 2")

    @each([*LISTS, COMMENTS])
    @pytest.mark.parametrize("body", [
        [{"id": "1"}],
        {"results": [{"id": "1"}]},
        {"results": [{"id": "1"}], "next_cursor": ""},
    ], ids=["plain list", "no cursor", "empty cursor"])
    def test_one_page(self, todoist, call, body):
        todoist.reply(Reply(200, body))
        assert call.on(todoist.client) == [{"id": "1"}]
        call.check(todoist.request())

    def test_a_failure_part_way_loses_the_earlier_pages(self, todoist):
        todoist.reply(Reply(200, {"results": [{"id": "1"}], "next_cursor": "c2"}), Reply(403, "no"))
        with pytest.raises(TodoistAPIError) as raised:
            todoist.client.get_labels()
        assert raised.value.status == 403
        assert len(todoist.requests) == 2

    def test_only_the_first_page_of_comments_is_read(self, todoist):
        """Odd: the rest are dropped without a word."""
        todoist.reply(Reply(200, {"results": [{"id": "c1"}], "next_cursor": "more"}))
        assert COMMENTS.on(todoist.client) == [{"id": "c1"}]
        COMMENTS.check(todoist.request())


def sync_answer(status):
    """A /sync reply giving `status` to the command that was sent."""
    return lambda request: Reply(200, {"sync_status": {request.json["commands"][0]["uuid"]: status}})


class TestRescheduleRecurring:
    def test_sends_one_command_with_a_new_uuid_each_time(self, todoist):
        todoist.reply(sync_answer("ok"), sync_answer("ok"))
        assert RESCHEDULE.on(todoist.client) is None
        assert RESCHEDULE.on(todoist.client) is None
        for request in todoist.requests:
            RESCHEDULE.check(request)
        first, second = [request.json["commands"][0]["uuid"] for request in todoist.requests]
        assert uuid.UUID(first).version == uuid.UUID(second).version == 4
        assert first != second

    @pytest.mark.parametrize("reply, reason", [
        (sync_answer({"error_code": 22, "error": "Item not found"}), "Item not found"),
        (Reply(200, {"sync_status": {}}), "None"),
        (Reply(200, {"sync_status": {"another-command": "ok"}}), "None"),
        (Reply(200, {"full_sync": True}), "None"),
    ], ids=["failed", "no status", "another command's status", "no sync_status"])
    def test_a_200_without_an_ok_is_an_error(self, todoist, reply, reason):
        todoist.reply(reply)
        with pytest.raises(TodoistAPIError, match=f"item_update failed for 7: .*{reason}") as raised:
            RESCHEDULE.on(todoist.client)
        assert type(raised.value) is TodoistAPIError
        assert (raised.value.status, raised.value.body) == (None, None)  # Odd: the 200 is not recorded.
        RESCHEDULE.check(todoist.request())


# ---------------------------------------------------------------------------
# Errors and retries
# ---------------------------------------------------------------------------

ATTACHMENT = Call("fetch_attachment_text", (FILE,), "GET", "")
RETRIED = [GET_TASK, DELETE_COMMENT, ATTACHMENT]
MOST_TRIES = 4  # the first and three more


def assert_api_error(todoist, call, status, body, requests=1):
    """`call` fails with the status and body Todoist gave, after exactly `requests` requests."""
    with pytest.raises(TodoistAPIError) as raised:
        call.on(todoist.client)
    assert type(raised.value) is TodoistAPIError
    assert (raised.value.status, raised.value.body) == (status, body)
    assert len(todoist.requests) == requests
    return str(raised.value)


def assert_network_error(todoist, call, requests):
    """`call` fails as if Todoist was never reached, after exactly `requests` requests."""
    with pytest.raises(TodoistNetworkError) as raised:
        call.on(todoist.client)
    assert (raised.value.status, raised.value.body) == (None, None)
    assert len(todoist.wait_for_requests(requests)) == requests
    return str(raised.value)


class TestErrors:
    @each(ALL_API_CALLS)
    def test_a_refusal_keeps_its_status_and_body(self, todoist, call):
        todoist.reply(Reply(404, "no such thing: é", {"Content-Type": "text/plain; charset=utf-8"}))
        message = assert_api_error(todoist, call, 404, "no such thing: é")
        assert message == f"Todoist API error 404 on {call.method} {call.path}: no such thing: é"
        call.check(todoist.request())

    def test_an_attachment_refusal_names_the_address(self, todoist):
        todoist.reply(Reply(404, "gone"))
        assert assert_api_error(todoist, ATTACHMENT, 404, "gone") == f"Failed to fetch attachment (404): {FILE}"

    @each(RETRIED)
    @pytest.mark.parametrize("status", [400, 401, 403, 408, 413, 429, 501, 505])
    def test_these_are_not_retried(self, todoist, call, status):
        todoist.reply(Reply(status, "no"))
        assert_api_error(todoist, call, status, "no")

    @each([*ALL_API_CALLS, ATTACHMENT])
    def test_a_hang_up_is_retried_unless_it_was_a_post(self, todoist, call):
        requests = 1 if call.method == "POST" else MOST_TRIES
        todoist.reply(*[HANG_UP] * requests)
        message = assert_network_error(todoist, call, requests)
        what = "fetching attachment" if call is ATTACHMENT else f"on {call.method} {call.path}"
        assert message.startswith(f"Network error {what}: ")

    @each([GET_TASK, CLOSE_TASK, DELETE_COMMENT])
    def test_no_answer_in_time_is_retried_unless_it_was_a_post(self, todoist, call):
        todoist.read_timeout = 0.2
        requests = 1 if call.method == "POST" else MOST_TRIES
        todoist.reply(*[STALL] * requests)
        assert_network_error(todoist, call, requests)

    def test_an_answer_cut_off_part_way_is_not_retried(self, todoist):
        """Odd: a GET that got no answer at all is tried again, and this one isn't."""
        todoist.reply(Reply(200, '{"id":', {"Content-Length": "50"}))
        assert_network_error(todoist, GET_TASK, 1)

    @each([GET_TASK, DELETE_COMMENT, CLOSE_TASK, create({}), RESCHEDULE, ATTACHMENT])
    def test_a_refused_connection_is_tried_once_more_even_for_a_post(self, offline, call):
        assert_network_error(offline, call, 0)
        assert offline.refused_connections == 2


class TestRetriedStatuses:
    @each(RETRIED)
    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    @pytest.mark.parametrize("failures", [1, 3])
    def test_recovers(self, todoist, call, status, failures):
        todoist.reply(*[Reply(status, "busy")] * failures, Reply(200, {}))
        call.on(todoist.client)
        assert len(todoist.requests) == failures + 1
        assert len({(request.method, request.target) for request in todoist.requests}) == 1
        assert {tuple(request.authorization) for request in todoist.requests} == {(f"Bearer {TOKEN}",)}

    @each(RETRIED)
    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    def test_gives_up_as_a_network_error(self, todoist, call, status):
        """Odd: Todoist did answer, but its status and body are lost."""
        todoist.reply(*[Reply(status, "busy")] * MOST_TRIES)
        assert_network_error(todoist, call, MOST_TRIES)

    @each(RETRIED)
    @pytest.mark.parametrize("status", [413, 429])
    def test_retry_after_makes_these_retried(self, todoist, call, status):
        todoist.reply(Reply(status, "slow down", {"Retry-After": "3600"}), Reply(200, {}))
        call.on(todoist.client)
        assert len(todoist.requests) == 2
        assert todoist.retry_afters == [3600]  # Odd: the client would sleep the whole hour.

    @each(RETRIED)
    @pytest.mark.parametrize("status", [413, 429])
    def test_giving_up_on_these_keeps_the_status(self, todoist, call, status):
        """Unlike a 5xx, the last answer comes back."""
        todoist.reply(*[Reply(status, "slow down", {"Retry-After": "2"})] * MOST_TRIES)
        assert_api_error(todoist, call, status, "slow down", requests=MOST_TRIES)
        assert todoist.retry_afters == [2, 2, 2]

    def test_retry_after_is_obeyed_on_a_503(self, todoist):
        todoist.reply(Reply(503, "busy", {"Retry-After": "7"}), Reply(200, {}))
        GET_TASK.on(todoist.client)
        assert todoist.retry_afters == [7]

    def test_a_retry_after_that_makes_no_sense_is_a_network_error(self, todoist):
        todoist.reply(Reply(429, "slow down", {"Retry-After": "soon"}))
        assert_network_error(todoist, GET_TASK, 1)

    @each(POSTS)
    def test_no_post_is_retried(self, todoist, call):
        todoist.reply(Reply(503, "busy", {"Retry-After": "1"}))
        assert_api_error(todoist, call, 503, "busy")
        assert todoist.retry_afters == []

    @pytest.mark.parametrize("status", [500, 502, 504, 413, 429])
    def test_a_post_is_sent_once_whatever_the_status(self, todoist, status):
        todoist.reply(Reply(status, "no", {"Retry-After": "1"}))
        assert_api_error(todoist, create({}), status, "no")


class TestTimeouts:
    @each(ALL_API_CALLS)
    def test_an_api_call_gets_the_default(self, todoist, call):
        todoist.reply(Reply(404))
        assert_api_error(todoist, call, 404, "")
        assert todoist.timeouts == [(5, 30)]

    def test_an_attachment_gets_longer_to_finish(self, todoist):
        todoist.reply(Reply(302, headers={"Location": "/moved.txt"}), Reply(200, "hi"))
        ATTACHMENT.on(todoist.client)
        assert todoist.timeouts == [(5, 120), (5, 120)]


# ---------------------------------------------------------------------------
# Redirects
# ---------------------------------------------------------------------------

def redirect(location, status=302):
    return Reply(status, headers={"Location": location})


class TestRedirects:
    @pytest.mark.parametrize("status", [307, 308])
    @pytest.mark.parametrize("location", ["/api/v1/tasks", "https://api.todoist.com/api/v1/tasks"],
                             ids=["relative", "absolute"])
    def test_a_redirected_create_is_sent_twice(self, todoist, status, location):
        """Odd: no other failure makes the client send a POST again."""
        todoist.reply(redirect(location, status), Reply(200, {"id": "7"}))
        call = create({"priority": 4}, priority=4)
        assert call.on(todoist.client) == {"id": "7"}
        assert len(todoist.requests) == 2
        for request in todoist.requests:
            call.check(request)

    @pytest.mark.parametrize("status", [301, 302, 303])
    def test_other_redirects_turn_a_create_into_a_read(self, todoist, status):
        """Odd: what the GET returns is handed back as the created task."""
        todoist.reply(redirect("/api/v1/tasks/7", status), Reply(200, {"id": "7"}))
        assert create({}).on(todoist.client) == {"id": "7"}
        sent, followed = todoist.requests
        create({}).check(sent)
        GET_TASK.check(followed)

    def test_plain_http_has_no_retries_and_no_timeout(self, todoist):
        """Odd: after such a redirect the client could wait for ever."""
        todoist.serve("http://api.todoist.com")
        todoist.reply(redirect("http://api.todoist.com/api/v1/tasks/7"), Reply(503, "busy"))
        assert_api_error(todoist, GET_TASK, 503, "busy", requests=2)
        assert todoist.timeouts == [(5, 30), None]
        assert todoist.requests[1].authorization == []

    def test_going_round_in_circles_is_a_network_error(self, todoist):
        todoist.reply(*[redirect("/api/v1/tasks/7")] * 31)
        assert_network_error(todoist, GET_TASK, 31)


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------

WITH_TOKEN = [f"Bearer {TOKEN}"]


class TestAttachments:
    @pytest.mark.parametrize("url, host, authorization", [
        (FILE, "files.todoist.com", WITH_TOKEN),
        ("https://api.todoist.com/notes.txt", "api.todoist.com", WITH_TOKEN),
        ("https://FILES.Todoist.COM/notes.txt", "files.todoist.com", WITH_TOKEN),
        ("HTTPS://files.todoist.com/notes.txt", "files.todoist.com", WITH_TOKEN),
        ("https://files.todoist.com:8443/notes.txt", "files.todoist.com:8443", WITH_TOKEN),
        ("https://files.todoist.com./notes.txt", "files.todoist.com.", []),
        ("https://todoist.com/notes.txt", "todoist.com", []),
        ("https://files.todoist.com.evil.com/notes.txt", "files.todoist.com.evil.com", []),
        ("https://files.todoist.com@evil.com/notes.txt", "evil.com", []),
        ("https://cdn.example/notes.txt", "cdn.example", []),
        # Odd: a name and password in the address replace the token.
        ("https://me:pw@files.todoist.com/notes.txt", "files.todoist.com", ["Basic bWU6cHc="]),
    ])
    def test_who_gets_the_token(self, todoist, url, host, authorization):
        todoist.serve(f"https://{host}")
        todoist.reply(Reply(200, "hello"))
        assert todoist.client.fetch_attachment_text(f"{url}?sig=a%2Fb") == "hello"
        request = todoist.request()
        assert (request.method, request.target, request.body) == ("GET", "/notes.txt?sig=a%2Fb", b"")
        assert request.headers["Host"] == host
        assert request.authorization == authorization

    @pytest.mark.parametrize("url", ["http://files.todoist.com/notes.txt", "ftp://files.todoist.com/x", "/notes.txt"])
    def test_anything_but_https_is_refused(self, todoist, url):
        with pytest.raises(TodoistAPIError, match="Refusing to fetch non-https attachment URL") as raised:
            todoist.client.fetch_attachment_text(url)
        assert type(raised.value) is TodoistAPIError
        assert todoist.requests == []

    def test_the_token_is_back_for_the_next_api_call(self, todoist):
        todoist.serve("https://cdn.example")
        todoist.reply(Reply(200, "hello"), Reply(200, {}))
        todoist.client.fetch_attachment_text("https://cdn.example/notes.txt")
        GET_TASK.on(todoist.client)
        GET_TASK.check(todoist.requests[1])

    @pytest.mark.parametrize("start, location, authorization", [
        (FILE, "/moved.txt", WITH_TOKEN),
        (FILE, "https://cdn.example/moved.txt", []),
        # Odd: both would be given the token if they were asked first.
        (FILE, "https://api.todoist.com/moved.txt", []),
        ("https://api.todoist.com/notes.txt", "https://files.todoist.com/moved.txt", []),
        (FILE, "https://files.todoist.com:8443/moved.txt", []),
        # Odd: an http address is refused, but a redirect to one is followed.
        (FILE, "http://files.todoist.com/moved.txt", []),
        ("https://cdn.example/notes.txt", "https://files.todoist.com/moved.txt", []),
    ])
    def test_a_redirect_keeps_the_token_only_on_the_same_host(self, todoist, start, location, authorization):
        todoist.serve("https://cdn.example", "https://files.todoist.com:8443", "http://files.todoist.com")
        todoist.reply(redirect(location), Reply(200, "hello"))
        assert todoist.client.fetch_attachment_text(start) == "hello"
        first, second = todoist.requests
        assert first.authorization == ([] if "cdn.example" in start else WITH_TOKEN)
        assert second.target == "/moved.txt"
        assert second.headers["Host"] == (urlsplit(location).netloc or "files.todoist.com")
        assert second.authorization == authorization

    @pytest.mark.parametrize("kind, text", [
        ("text/plain; charset=utf-8", "café"),
        ("application/json", "café"),
        ("text/plain", "cafÃ©"),  # Odd: UTF-8 text with no charset named is garbled.
    ])
    def test_how_the_text_is_decoded(self, todoist, kind, text):
        todoist.reply(Reply(200, "café", {"Content-Type": kind}))
        assert ATTACHMENT.on(todoist.client) == text
