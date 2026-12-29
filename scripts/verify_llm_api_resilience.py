from yunyu_shortvideo_factory import llm


class FakeResponse:
    status_code = 200
    text = '{"ok":true}'

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": "OK"}}]}


def main() -> None:
    original_send = llm._send_openai_request
    original_sleep = llm.time.sleep
    calls = {"count": 0}
    urls: list[str] = []
    connection_headers: list[str] = []

    def flaky_send(url, headers, payload, timeout):
        calls["count"] += 1
        urls.append(url)
        connection_headers.append(headers.get("Connection", ""))
        if calls["count"] < 3:
            raise llm.requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING")
        return FakeResponse()

    try:
        llm.time.sleep = lambda *_args, **_kwargs: None
        llm._send_openai_request = flaky_send
        response = llm._post_openai_chat("https://api.deepseek.com/v1", "test-key", {"model": "x"}, timeout=1)
        assert response.json()["choices"][0]["message"]["content"] == "OK"
        assert calls["count"] == 3
        assert urls[-1] == "https://api.deepseek.com/chat/completions"
        assert connection_headers[-1].lower() == "close"

        def broken_send(url, headers, payload, timeout):
            raise llm.requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING")

        llm._send_openai_request = broken_send
        try:
            llm._post_openai_chat("https://api.example.com/v1", "test-key", {"model": "x"}, timeout=1)
        except RuntimeError as exc:
            message = str(exc)
            assert "第三方文案 API" in message
            assert "SSL" in message
            assert "已自动重试" in message
            assert "test-key" not in message
        else:
            raise AssertionError("expected RuntimeError")
    finally:
        llm._send_openai_request = original_send
        llm.time.sleep = original_sleep

    print("OK")


if __name__ == "__main__":
    main()
