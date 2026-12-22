from story_teller.cli import main


def test_generate_prints_review_url(monkeypatch, capsys):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"id": "abc123"}

    def post(url, json, timeout):
        assert json["overrides"] == {"theme": "betrayal", "story_format": "dialogue"}
        return Response()

    monkeypatch.setattr("story_teller.cli.httpx.post", post)
    assert main(["generate", "--theme", "betrayal", "--story-format", "dialogue"]) == 0
    assert "http://127.0.0.1:8765" in capsys.readouterr().out
