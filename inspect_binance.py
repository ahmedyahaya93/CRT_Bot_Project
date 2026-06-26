import urllib.request, json
url = 'https://testnet.binance.vision/api/v3/exchangeInfo?symbol=BTCUSDT'
with urllib.request.urlopen(url, timeout=20) as r:
    data = json.load(r)
print(json.dumps(data['symbols'][0]['filters'], indent=2))
