from backend.core.observability.sentry import scrub_capability_urls


def test_capability_tokens_never_reach_sentry() -> None:
    for prefix in ("media", "objects", "embeds", "share-links", "public-apps"):
        event = {"request": {"url": f"https://lodge.test/api/{prefix}/m1.secret.token/rest?x=1"}}

        scrubbed = scrub_capability_urls(event)

        assert scrubbed["request"]["url"] == (
            f"https://lodge.test/api/{prefix}/<capability>/rest?x=1"
        )


def test_ordinary_urls_and_events_without_a_request_pass_unchanged() -> None:
    url = "https://lodge.test/api/projects/p/files/f/content"
    assert scrub_capability_urls({"request": {"url": url}}) == {"request": {"url": url}}
    assert scrub_capability_urls({"message": "x"}) == {"message": "x"}
