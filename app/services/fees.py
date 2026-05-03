from loguru import logger

from app.config import settings

# Polymarket taker fee rates by category (as of March 2026)
# Formula: fee = shares * feeRate * p * (1 - p), where p is price in 0-1
POLYMARKET_FEE_RATES: dict[str, float] = {
    "Geopolitics": 0.0,
    "Sports": 0.03,
    "Finance": 0.04,
    "Politics": 0.04,
    "Tech": 0.04,
    "Mentions": 0.04,
    "Economics": 0.05,
    "Culture": 0.05,
    "Weather": 0.05,
    "Other": 0.05,
    "Crypto": 0.072,
}

DEFAULT_POLYMARKET_FEE_RATE = 0.05


def calculate_polymarket_fee(
    price: float, shares: float, category: str,
) -> float:
    """Calculate Polymarket taker fee.

    Args:
        price: share price in 0-100 range (bot convention)
        shares: number of shares
        category: market category string from Gamma API

    Returns:
        fee in dollar terms
    """
    p = price / 100.0
    fee_rate = POLYMARKET_FEE_RATES.get(category, None)
    if fee_rate is None:
        fee_rate = DEFAULT_POLYMARKET_FEE_RATE
        if category:
            logger.warning(
                f"Unknown Polymarket category '{category}', "
                f"using default fee rate {fee_rate}"
            )
    return shares * fee_rate * p * (1.0 - p)


def calculate_predictfun_fee(
    price: float, shares: float, discount: bool | None = None,
) -> float:
    """Calculate Predict.fun taker fee.

    Args:
        price: share price in 0-100 range (bot convention)
        shares: number of shares
        discount: apply 10% fee discount; defaults to settings value

    Returns:
        fee in dollar terms
    """
    if discount is None:
        discount = settings.predictfun_fee_discount
    p = price / 100.0
    fee = 0.02 * min(p, 1.0 - p) * shares
    if discount:
        fee *= 0.9
    return fee


def polymarket_net_factor(price: float, category: str) -> float:
    """Fraction of gross shares actually received after Polymarket fee.

    net_shares = gross_shares * factor

    Args:
        price: share price 0-100
        category: Polymarket market category

    Returns:
        factor in (0, 1]
    """
    p = price / 100.0
    if p <= 0 or p >= 1:
        return 1.0
    fee_rate = POLYMARKET_FEE_RATES.get(category, DEFAULT_POLYMARKET_FEE_RATE)
    # fee_dollars = gross * fee_rate * p * (1-p)
    # fee_in_shares = fee_dollars / p = gross * fee_rate * (1-p)
    return max(1.0 - fee_rate * (1.0 - p), 0.01)


def predictfun_net_factor(
    price: float, discount: bool | None = None,
) -> float:
    """Fraction of gross shares actually received after Predict.fun fee.

    net_shares = gross_shares * factor

    Args:
        price: share price 0-100
        discount: apply 10% fee discount; defaults to settings value

    Returns:
        factor in (0, 1]
    """
    if discount is None:
        discount = settings.predictfun_fee_discount
    p = price / 100.0
    if p <= 0:
        return 1.0
    q = min(p, 1.0 - p)
    base_rate = 0.02
    if discount:
        base_rate *= 0.9
    # fee_dollars = base_rate * q * gross
    # fee_in_shares = fee_dollars / p = base_rate * q / p * gross
    return max(1.0 - base_rate * q / p, 0.01)


def calculate_balanced_shares(
    target_net: float,
    poly_price: float,
    pred_price: float,
    category: str,
    poly_is_yes: bool,
) -> tuple[float, float, float]:
    """Calculate gross shares per platform so both yield equal net shares.

    Args:
        target_net: desired net shares on each side
        poly_price: Polymarket side price 0-100
        pred_price: Predict.fun side price 0-100
        category: Polymarket market category
        poly_is_yes: True if Polymarket is buying YES side

    Returns:
        (poly_gross, pred_gross, actual_net)
    """
    pf = polymarket_net_factor(poly_price, category)
    rf = predictfun_net_factor(pred_price)

    poly_gross = target_net / pf
    pred_gross = target_net / rf

    logger.debug(
        f"Balanced shares: target_net={target_net:.2f} | "
        f"poly_factor={pf:.4f} → gross={poly_gross:.2f} | "
        f"pred_factor={rf:.4f} → gross={pred_gross:.2f}"
    )

    return round(poly_gross, 2), round(pred_gross, 2), round(target_net, 2)


def calculate_net_profit(
    yes_price: float,
    no_price: float,
    yes_shares: float,
    no_shares: float,
    yes_platform: str,
    no_platform: str,
    category: str,
) -> tuple[float, float, float, float]:
    """Calculate net profit after fees for an arbitrage opportunity.

    Uses balanced shares (same logic as executor) so that screening
    numbers match actual trade economics.

    Args:
        yes_price: YES ask price (0-100)
        no_price: NO ask price (0-100)
        yes_shares: shares available at YES ask
        no_shares: shares available at NO ask
        yes_platform: "Polymarket" or "Predict.fun"
        no_platform: "Polymarket" or "Predict.fun"
        category: Polymarket market category

    Returns:
        (poly_fee, pred_fee, net_profit, tradeable_shares) in dollar terms
    """
    tradeable_shares = min(yes_shares, no_shares)

    # Determine platform prices
    if yes_platform == "Polymarket":
        poly_price, pred_price = yes_price, no_price
    else:
        poly_price, pred_price = no_price, yes_price

    # Balance shares so both sides yield equal net after fees
    pf = polymarket_net_factor(poly_price, category)
    rf = predictfun_net_factor(pred_price)
    target_net = tradeable_shares * min(pf, rf)

    poly_gross = target_net / pf
    pred_gross = target_net / rf

    # Fees on balanced gross shares
    poly_fee = calculate_polymarket_fee(poly_price, poly_gross, category)
    pred_fee = calculate_predictfun_fee(pred_price, pred_gross)

    # Profit: payout (net shares) minus cost minus fees
    total_cost = (poly_price / 100.0) * poly_gross + (pred_price / 100.0) * pred_gross
    total_fees = poly_fee + pred_fee
    net_profit = target_net - total_cost - total_fees

    return poly_fee, pred_fee, net_profit, tradeable_shares
