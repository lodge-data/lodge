WITH coinbase AS (
    SELECT
        product_id AS symbol,
        timestamp,
        provider,
        price AS close_price,
        volume_24h AS volume,
        'tick' AS observation_type
    FROM coinbase_ticks
),
coingecko AS (
    SELECT
        symbol,
        timestamp,
        provider,
        price_usd AS close_price,
        total_volume_usd AS volume,
        'market_chart' AS observation_type
    FROM coingecko_market_chart
),
yahoo AS (
    SELECT
        ticker AS symbol,
        timestamp,
        provider,
        close AS close_price,
        volume,
        interval AS observation_type
    FROM yahoo_intraday_bars
)
SELECT
    market_symbols.symbol,
    market_symbols.display_name,
    market_symbols.asset_class,
    market_symbols.exchange,
    observations.timestamp,
    observations.provider,
    observations.close_price,
    observations.volume,
    observations.observation_type
FROM (
    SELECT * FROM coinbase
    UNION ALL
    SELECT * FROM coingecko
    UNION ALL
    SELECT * FROM yahoo
) AS observations
JOIN market_symbols ON market_symbols.symbol = observations.symbol;
