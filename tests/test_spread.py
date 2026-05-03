from app.models.market import Market
from app.models.orderbook import OrderBookData
from app.services import spread as spread_module
from app.services.spread import find_spreads


def test_find_spreads_returns_profitable_cross_market_opportunity(monkeypatch):
    monkeypatch.setattr(spread_module.settings, "spread_threshold", 100.0)
    monkeypatch.setattr(spread_module.settings, "min_ask_shares", 10.0)
    monkeypatch.setattr(spread_module.settings, "min_net_profit", 0.0)

    poly_market = Market(
        id="poly-1",
        title="Will BTC close above $100k?",
        platform="polymarket",
        url="https://polymarket.example",
        category="Crypto",
    )
    pred_market = Market(
        id="pred-1",
        title="Will BTC close above $100k?",
        platform="predictfun",
        url="https://predict.example",
    )
    poly_ob = OrderBookData(
        best_yes_ask=40.0,
        best_no_ask=65.0,
        yes_ask_shares=100.0,
        no_ask_shares=100.0,
    )
    pred_ob = OrderBookData(
        best_yes_ask=60.0,
        best_no_ask=50.0,
        yes_ask_shares=100.0,
        no_ask_shares=100.0,
    )

    results = find_spreads(poly_market, pred_market, poly_ob, pred_ob)

    assert len(results) == 1
    assert results[0].platform_yes == "Polymarket"
    assert results[0].platform_no == "Predict.fun"
    assert results[0].spread == 90.0
