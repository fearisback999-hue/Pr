import pytest

from tt_engine.feeds import EchoTikFeed, KalodataFeed, MockFeed, get_feed


def test_mock_feed_shapes():
    records = MockFeed().fetch(lookback_days=35)
    assert len(records) >= 5
    rec = records[0]
    assert len(rec.metrics) == 35
    # Metrics are sorted oldest → newest and carry every detection field.
    dates = [m.date for m in rec.metrics]
    assert dates == sorted(dates)
    m = rec.metrics[-1]
    for attr in ("units", "gmv", "price", "sellers", "promo_videos", "ads", "avg_ad_age"):
        assert getattr(m, attr) is not None
    assert rec.reviews  # the scalp massager carries a review corpus


def test_mock_feed_is_deterministic():
    a = MockFeed(seed=7).fetch()
    b = MockFeed(seed=7).fetch()
    assert [m.units for m in a[0].metrics] == [m.units for m in b[0].metrics]


def test_get_feed_resolves_mock():
    assert isinstance(get_feed("mock"), MockFeed)


def test_get_feed_unknown_raises():
    with pytest.raises(ValueError):
        get_feed("nope")


def test_vendor_feeds_fail_loud_without_keys():
    # Stubs must raise (never silently serve stale data) when unconfigured.
    with pytest.raises(RuntimeError):
        KalodataFeed(api_key="").fetch()
    with pytest.raises(RuntimeError):
        EchoTikFeed(api_key="").fetch()


def test_vendor_feeds_refuse_even_with_a_key_and_point_to_csv():
    """No guessed endpoints: with or without a key, the stubs say what to do instead."""
    from tt_engine.feeds import FeedNotConnected
    for feed in (KalodataFeed(api_key="dummy"), EchoTikFeed(api_key="dummy"),
                 KalodataFeed(api_key=""), EchoTikFeed(api_key="")):
        with pytest.raises(FeedNotConnected) as e:
            feed.fetch()
        assert "import-csv" in str(e.value)
        assert "third-party estimate" in str(e.value)


def test_vendor_feed_modules_contain_no_guessed_urls():
    import inspect

    from tt_engine.feeds import echotik, kalodata
    for mod in (kalodata, echotik):
        src = inspect.getsource(mod)
        assert "http://" not in src and "https://" not in src, mod.__name__


def test_cli_turns_an_unconnected_feed_into_a_clear_error(tmp_path, monkeypatch, capsys):
    from tt_engine import cli, pipeline
    from tt_engine.feeds import FeedNotConnected

    def refuse(*a, **k):
        raise FeedNotConnected("not connected; use import-csv")
    monkeypatch.setattr(pipeline, "daily", refuse)
    rc = cli.main(["--db", str(tmp_path / "f.db"), "daily"])
    assert rc == 2
    assert "import-csv" in capsys.readouterr().err
