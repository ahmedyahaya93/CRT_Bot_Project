import json
import crt_bot_run as bot

captured = {}


def fake_private_request(method, path, params=None):
    captured['method'] = method
    captured['path'] = path
    captured['params'] = params
    return {'orderId': 12345, 'status': 'NEW'}

bot.private_request = fake_private_request
bot.open_positions = []
bot.orders_sent = 0

setup = {'type': 'SSL', 'candle': {'l': 100.0, 'h': 101.0}, 'prev': {'l': 100.0, 'h': 101.0}}
bot.place_stop_limit(setup, 1000.0)

with open('order_payload.json', 'w', encoding='utf-8') as f:
    json.dump(captured, f, indent=2)
print('wrote order_payload.json')
