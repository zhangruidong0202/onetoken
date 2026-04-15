"""
Comprehensive tests for the onetoken Account class.

Tests cover:
- Account initialization and properties
- Placing different order types (buy/sell, with options, tags, client_oid)
- Cancelling orders (by client_oid, exchange_oid, cancel_all)
- Querying orders (pending list, order list, by oid)
- Amending orders
- Account info retrieval and market conditions (empty positions, margin accounts)
- Place and cancel workflow
- Dealt transactions
- Withdraw, deposit, borrow/repay, margin transfer operations
- Error handling (timeouts, 4xx, 5xx, non-JSON responses)
- Helper functions (gen_sign, gen_nonce, get_name_exchange, get_trans_host, get_ws_host)
- Info model (balance, get_total_amount, get_margin_acc_info)
- Order model (statuses, from_dict, string representations)
"""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from onetoken.account import (
    Account,
    gen_nonce,
    gen_sign,
    get_name_exchange,
    get_trans_host,
    get_ws_host,
)
from onetoken.model import Info, Order
from onetoken.rpcutil import HTTPError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(coro):
    """Run an async coroutine in a fresh event loop (safe for sync test runners)."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _make_account(symbol='binance/test_user', api_key='test_key', api_secret='test_secret'):
    """Create an Account instance with a mocked session so no real HTTP calls are made."""
    with patch('onetoken.account.aiohttp.ClientSession'):
        acc = Account(symbol, api_key, api_secret)
    # Replace the keep_connection task so it doesn't run in the background
    acc.tasks_keep_connection.cancel()
    acc.closed = True
    return acc


# ---------------------------------------------------------------------------
# Helper function tests
# ---------------------------------------------------------------------------

class TestHelperFunctions:
    def test_get_trans_host(self):
        host = get_trans_host('binance')
        assert 'binance' in host
        assert host.endswith('/binance')

    def test_get_ws_host(self):
        host = get_ws_host('binance', 'test_user')
        assert 'binance' in host
        assert 'test_user' in host

    def test_get_name_exchange(self):
        name, exchange = get_name_exchange('binance/test_user')
        assert name == 'test_user'
        assert exchange == 'binance'

    def test_get_name_exchange_with_margin(self):
        name, exchange = get_name_exchange('huobip/test_user/btc.usdt')
        assert name == 'test_user/btc.usdt'
        assert exchange == 'huobip'

    def test_gen_nonce_is_string(self):
        nonce = gen_nonce()
        assert isinstance(nonce, str)
        assert int(nonce) > 0

    def test_gen_nonce_increases(self):
        n1 = int(gen_nonce())
        n2 = int(gen_nonce())
        assert n2 >= n1

    def test_gen_sign_returns_hex_string(self):
        sig = gen_sign('my_secret', 'GET', '/binance/test/orders', '12345', '')
        assert isinstance(sig, str)
        assert len(sig) == 64  # SHA-256 hex digest

    def test_gen_sign_consistency(self):
        sig1 = gen_sign('secret', 'POST', '/path', '100', '{"key":"val"}')
        sig2 = gen_sign('secret', 'POST', '/path', '100', '{"key":"val"}')
        assert sig1 == sig2

    def test_gen_sign_different_for_different_inputs(self):
        sig1 = gen_sign('secret', 'GET', '/path', '100', '')
        sig2 = gen_sign('secret', 'POST', '/path', '100', '')
        assert sig1 != sig2

    def test_gen_sign_with_none_data(self):
        sig = gen_sign('secret', 'GET', '/path', '100', None)
        assert isinstance(sig, str)
        assert len(sig) == 64


# ---------------------------------------------------------------------------
# Account initialisation tests
# ---------------------------------------------------------------------------

class TestAccountInit:
    def test_basic_init(self):
        acc = _make_account('binance/test_user', 'key123', 'secret456')
        assert acc.symbol == 'binance/test_user'
        assert acc.api_key == 'key123'
        assert acc.api_secret == 'secret456'
        assert acc.exchange == 'binance'
        assert acc.name == 'test_user'
        assert acc.margin_contract is None

    def test_margin_account_init(self):
        acc = _make_account('huobip/test_user/btc.usdt', 'key', 'secret')
        assert acc.exchange == 'huobip'
        assert acc.name == 'test_user'
        assert acc.margin_contract == 'huobip/btc.usdt'

    def test_str_repr(self):
        acc = _make_account('okex/demo1')
        assert 'okex/demo1' in str(acc)
        assert 'Account' in repr(acc)

    def test_trans_path(self):
        acc = _make_account('binance/test_user')
        assert acc.trans_path.endswith('/test_user')
        assert 'binance' in acc.trans_path

    def test_is_running_initially_closed(self):
        acc = _make_account()
        # We set closed=True in _make_account
        assert not acc.is_running


# ---------------------------------------------------------------------------
# Place order tests
# ---------------------------------------------------------------------------

class TestPlaceOrder:
    def test_place_buy_order(self):
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_123', 'client_oid': 'cli_123'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=50000, bs='b', amount=0.01
            ))
        assert err is None
        assert result['exchange_oid'] == 'exg_123'

    def test_place_sell_order(self):
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_456', 'client_oid': 'cli_456'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=60000, bs='s', amount=0.5
            ))
        assert err is None
        assert result['exchange_oid'] == 'exg_456'

    def test_place_order_with_client_oid(self):
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_789', 'client_oid': 'my_custom_oid'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.place_order(
                con='binance/eth.usdt', price=3000, bs='b', amount=1.0,
                client_oid='my_custom_oid'
            ))
        assert err is None
        assert result['client_oid'] == 'my_custom_oid'
        # Verify the data sent to api_call includes client_oid
        call_args = mock_call.call_args
        assert call_args[1]['data']['client_oid'] == 'my_custom_oid'

    def test_place_order_with_tags(self):
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_t1'}, None)
        tags = {'strategy': 'grid', 'version': '1.0'}
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=45000, bs='b', amount=0.1, tags=tags
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['tags'] == tags

    def test_place_order_with_options(self):
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_opt1'}, None)
        options = {'close': True}  # e.g., close position option for futures
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.place_order(
                con='bitmex/btc.usd', price=50000, bs='s', amount=100, options=options
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['options'] == options

    def test_place_order_with_all_params(self):
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_all'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=55000, bs='b', amount=0.5,
                client_oid='custom_oid_123', tags={'src': 'test'}, options={'type': 'limit'}
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['contract'] == 'binance/btc.usdt'
        assert call_data['price'] == 55000
        assert call_data['bs'] == 'b'
        assert call_data['amount'] == 0.5
        assert call_data['client_oid'] == 'custom_oid_123'
        assert call_data['tags'] == {'src': 'test'}
        assert call_data['options'] == {'type': 'limit'}

    def test_place_order_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_4XX, 'Insufficient balance')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=99999, bs='b', amount=1000
            ))
        assert result is None
        assert err is not None
        assert 'Insufficient balance' in str(err)

    def test_place_order_timeout(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.TIMEOUT, '')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=50000, bs='b', amount=0.01
            ))
        assert result is None
        assert err is not None
        assert err.code == HTTPError.TIMEOUT

    def test_place_order_server_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_5XX, 'Internal Server Error')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=50000, bs='s', amount=0.01
            ))
        assert result is None
        assert err.code == HTTPError.RESPONSE_5XX

    def test_place_order_small_amount(self):
        """Test placing an order with a very small amount (minimum trade size)."""
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_small'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=50000, bs='b', amount=0.00001
            ))
        assert err is None
        assert result['exchange_oid'] == 'exg_small'

    def test_place_order_large_amount(self):
        """Test placing an order with a large amount."""
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_large'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=50000, bs='s', amount=1000
            ))
        assert err is None
        assert result['exchange_oid'] == 'exg_large'

    def test_place_order_zero_price(self):
        """Test placing a market order with price=0 (some exchanges support this)."""
        acc = _make_account()
        mock_response = ({'exchange_oid': 'exg_market'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=0, bs='b', amount=0.01
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['price'] == 0

    def test_place_order_different_contracts(self):
        """Test placing orders on different exchange/contract pairs."""
        acc = _make_account()
        contracts = [
            'binance/btc.usdt',
            'okex/eth.btc',
            'huobip/eos.usdt',
            'bitmex/btc.usd',
        ]
        for con in contracts:
            mock_response = ({'exchange_oid': f'exg_{con}'}, None)
            with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
                result, err = _run(acc.place_order(con=con, price=100, bs='b', amount=1))
            assert err is None
            call_data = mock_call.call_args[1]['data']
            assert call_data['contract'] == con


# ---------------------------------------------------------------------------
# Cancel order tests
# ---------------------------------------------------------------------------

class TestCancelOrder:
    def test_cancel_use_client_oid(self):
        acc = _make_account()
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_use_client_oid('cli_oid_1'))
        assert err is None
        assert result['status'] == 'success'
        call_args = mock_call.call_args
        assert call_args[1]['params']['client_oid'] == 'cli_oid_1'

    def test_cancel_use_client_oid_batch(self):
        acc = _make_account()
        mock_response = ({'cancelled': 3}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_use_client_oid('oid1', 'oid2', 'oid3'))
        assert err is None
        call_args = mock_call.call_args
        assert 'oid1' in call_args[1]['params']['client_oid']
        assert 'oid2' in call_args[1]['params']['client_oid']
        assert 'oid3' in call_args[1]['params']['client_oid']

    def test_cancel_use_exchange_oid(self):
        acc = _make_account()
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_use_exchange_oid('exg_oid_1'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['exchange_oid'] == 'exg_oid_1'

    def test_cancel_use_exchange_oid_batch(self):
        acc = _make_account()
        mock_response = ({'cancelled': 2}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_use_exchange_oid('exg1', 'exg2'))
        assert err is None
        call_args = mock_call.call_args
        oid_str = call_args[1]['params']['exchange_oid']
        assert 'exg1' in oid_str
        assert 'exg2' in oid_str

    def test_cancel_all_no_contract(self):
        acc = _make_account()
        mock_response = ({'cancelled': 5}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_all())
        assert err is None
        # When no contract is given, params should be empty
        call_args = mock_call.call_args
        assert call_args[1]['params'] == {}

    def test_cancel_all_with_contract(self):
        acc = _make_account()
        mock_response = ({'cancelled': 3}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_all(contract='binance/btc.usdt'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['contract'] == 'binance/btc.usdt'

    def test_cancel_order_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_4XX, 'Order not found')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.cancel_use_client_oid('nonexistent_oid'))
        assert result is None
        assert err is not None


# ---------------------------------------------------------------------------
# Get order list / pending list tests
# ---------------------------------------------------------------------------

class TestGetOrderList:
    def test_get_pending_list_no_contract(self):
        acc = _make_account()
        mock_orders = ([{'exchange_oid': 'o1', 'status': 'pending'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders):
            result, err = _run(acc.get_pending_list())
        assert err is None
        assert len(result) == 1

    def test_get_pending_list_with_contract(self):
        acc = _make_account()
        mock_orders = ([{'exchange_oid': 'o1'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders) as mock_call:
            result, err = _run(acc.get_pending_list(contract='binance/btc.usdt'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['contract'] == 'binance/btc.usdt'

    def test_get_order_list_active(self):
        acc = _make_account()
        mock_orders = ([{'exchange_oid': 'o1', 'status': 'pending'},
                        {'exchange_oid': 'o2', 'status': 'part-deal-pending'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders) as mock_call:
            result, err = _run(acc.get_order_list(contract='binance/btc.usdt', state='active'))
        assert err is None
        assert len(result) == 2
        call_args = mock_call.call_args
        assert call_args[1]['params']['state'] == 'active'

    def test_get_order_list_ended(self):
        acc = _make_account()
        mock_orders = ([{'exchange_oid': 'o1', 'status': 'dealt'},
                        {'exchange_oid': 'o2', 'status': 'withdrawn'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders) as mock_call:
            result, err = _run(acc.get_order_list(state='end'))
        assert err is None
        assert len(result) == 2
        call_args = mock_call.call_args
        assert call_args[1]['params']['state'] == 'end'

    def test_get_order_list_empty(self):
        acc = _make_account()
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=([], None)):
            result, err = _run(acc.get_order_list())
        assert err is None
        assert result == []

    def test_get_order_list_from_db(self):
        acc = _make_account()
        mock_orders = ([{'exchange_oid': 'o1'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders) as mock_call:
            result, err = _run(acc.get_order_list_from_db(contract='binance/btc.usdt', state='end'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['helper'] == 'db'


# ---------------------------------------------------------------------------
# Get order by OID tests
# ---------------------------------------------------------------------------

class TestGetOrderByOid:
    def test_get_order_use_client_oid_single(self):
        acc = _make_account()
        mock_order = ([{'client_oid': 'cli1', 'status': 'pending'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_order) as mock_call:
            result, err = _run(acc.get_order_use_client_oid('cli1'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['client_oid'] == 'cli1'

    def test_get_order_use_client_oid_batch(self):
        acc = _make_account()
        mock_orders = ([{'client_oid': 'cli1'}, {'client_oid': 'cli2'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders) as mock_call:
            result, err = _run(acc.get_order_use_client_oid('cli1', 'cli2'))
        assert err is None
        oid_param = mock_call.call_args[1]['params']['client_oid']
        assert 'cli1' in oid_param
        assert 'cli2' in oid_param

    def test_get_order_use_exchange_oid_single(self):
        acc = _make_account()
        mock_order = ([{'exchange_oid': 'exg1', 'status': 'dealt'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_order) as mock_call:
            result, err = _run(acc.get_order_use_exchange_oid('exg1'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['exchange_oid'] == 'exg1'

    def test_get_order_use_exchange_oid_batch(self):
        acc = _make_account()
        mock_orders = ([{'exchange_oid': 'e1'}, {'exchange_oid': 'e2'}, {'exchange_oid': 'e3'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_orders) as mock_call:
            result, err = _run(acc.get_order_use_exchange_oid('e1', 'e2', 'e3'))
        assert err is None
        oid_param = mock_call.call_args[1]['params']['exchange_oid']
        assert 'e1' in oid_param and 'e2' in oid_param and 'e3' in oid_param


# ---------------------------------------------------------------------------
# Amend order tests
# ---------------------------------------------------------------------------

class TestAmendOrder:
    def test_amend_order_use_client_oid(self):
        acc = _make_account()
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.amend_order_use_client_oid('cli_oid_1', price=51000, amount=0.02))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['data']['price'] == 51000
        assert call_args[1]['data']['amount'] == 0.02
        assert call_args[1]['params']['client_oid'] == 'cli_oid_1'

    def test_amend_order_use_exchange_oid(self):
        acc = _make_account()
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.amend_order_use_exchange_oid('exg_oid_1', price=52000, amount=0.03))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['data']['price'] == 52000
        assert call_args[1]['data']['amount'] == 0.03
        assert call_args[1]['params']['exchange_oid'] == 'exg_oid_1'

    def test_amend_order_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_4XX, 'Order not found')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.amend_order_use_client_oid('bad_oid', 100, 1))
        assert result is None
        assert err is not None


# ---------------------------------------------------------------------------
# Get info tests (different market conditions)
# ---------------------------------------------------------------------------

class TestGetInfo:
    def test_get_info_success(self):
        acc = _make_account()
        mock_info = {
            'balance': 10000.0,
            'cash': 5000.0,
            'market_value': 5000.0,
            'position': [
                {
                    'contract': 'btc',
                    'total_amount': 0.5,
                    'market_value': 5000.0,
                }
            ]
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        assert err is None
        assert isinstance(info, Info)
        assert info.balance == 10000.0

    def test_get_info_empty_positions(self):
        """Simulate an account with no open positions."""
        acc = _make_account()
        mock_info = {
            'balance': 1000.0,
            'cash': 1000.0,
            'market_value': 0.0,
            'position': []
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        assert err is None
        assert info.balance == 1000.0
        assert info.get_total_amount('btc') == 0.0

    def test_get_info_multiple_positions(self):
        """Simulate an account with positions in multiple assets."""
        acc = _make_account()
        mock_info = {
            'balance': 50000.0,
            'cash': 10000.0,
            'market_value': 40000.0,
            'position': [
                {'contract': 'btc', 'total_amount': 0.5, 'market_value': 25000.0},
                {'contract': 'eth', 'total_amount': 10.0, 'market_value': 15000.0},
            ]
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        assert err is None
        assert info.get_total_amount('btc') == 0.5
        assert info.get_total_amount('eth') == 10.0
        assert info.get_total_amount('doge') == 0.0

    def test_get_info_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.TIMEOUT, '')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            info, err = _run(acc.get_info())
        assert info is None
        assert err is not None

    def test_get_info_non_dict_response(self):
        """Test handling when the API returns a non-dict response."""
        acc = _make_account()
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=('unexpected string', None)):
            info, err = _run(acc.get_info())
        assert info is None
        assert isinstance(err, ValueError)

    def test_get_info_margin_account(self):
        """Test get_info for a margin account that extracts specific position info."""
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_info = {
            'balance': 100000.0,
            'cash': 50000.0,
            'market_value': 50000.0,
            'position': [
                {
                    'contract': 'btc.usdt',
                    'total_amount': 1.0,
                    'market_value': 50000.0,
                    'value_cny': 350000.0,
                    'value_cny_base': 50000.0,
                    'value_cny_coin': 300000.0,
                    'market_value_coin': 45000.0,
                    'market_value_base': 5000.0,
                    'amount_coin': 1.0,
                    'available_coin': 0.8,
                    'frozen_coin': 0.2,
                    'loan_coin': 0.0,
                    'amount_base': 5000.0,
                    'available_base': 4000.0,
                    'frozen_base': 1000.0,
                    'loan_base': 0.0,
                    'risk_rate': 2.5,
                }
            ]
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        assert err is None
        assert isinstance(info, Info)
        # The margin info should have restructured position data
        assert 'position' in info.data

    def test_get_info_margin_account_missing_position(self):
        """Margin account where the target position doesn't exist."""
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_info = {
            'balance': 1000.0,
            'cash': 1000.0,
            'market_value': 0.0,
            'position': []  # No positions at all
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        # When margin contract position is missing, get_margin_acc_info returns None
        assert info is None
        assert err is None


# ---------------------------------------------------------------------------
# Place and cancel tests
# ---------------------------------------------------------------------------

class TestPlaceAndCancel:
    def test_place_and_cancel_success_with_exchange_oid(self):
        acc = _make_account()
        place_response = ({'exchange_oid': 'exg_pc1', 'client_oid': 'cli_pc1'}, None)
        cancel_response = ({'status': 'cancelled'}, None)

        call_count = 0

        async def mock_api_call(method, endpoint, **kwargs):
            nonlocal call_count
            call_count += 1
            if method == 'post':
                return place_response
            elif method == 'delete':
                return cancel_response
            return (None, None)

        with patch.object(acc, 'api_call', side_effect=mock_api_call):
            result, err = _run(acc.place_and_cancel(
                con='binance/btc.usdt', price=50000, bs='b', amount=0.01, sleep=0
            ))
        assert err is None
        assert result[0]['exchange_oid'] == 'exg_pc1'
        assert result[1]['status'] == 'cancelled'

    def test_place_and_cancel_place_fails(self):
        acc = _make_account()
        place_error = HTTPError(HTTPError.RESPONSE_4XX, 'Bad request')

        async def mock_api_call(method, endpoint, **kwargs):
            if method == 'post':
                return (None, place_error)
            return (None, None)

        with patch.object(acc, 'api_call', side_effect=mock_api_call):
            result, err = _run(acc.place_and_cancel(
                con='binance/btc.usdt', price=50000, bs='b', amount=0.01, sleep=0
            ))
        # When place fails, it returns early with the error
        assert err is not None


# ---------------------------------------------------------------------------
# Get status tests
# ---------------------------------------------------------------------------

class TestGetStatus:
    def test_get_status_success(self):
        acc = _make_account()
        mock_status = ({'status': 'ok', 'exchange': 'binance'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_status):
            result, err = _run(acc.get_status())
        assert err is None
        assert result['status'] == 'ok'

    def test_get_status_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_5XX, 'Server down')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.get_status())
        assert result is None
        assert err is not None


# ---------------------------------------------------------------------------
# Dealt transactions tests
# ---------------------------------------------------------------------------

class TestDealtTrans:
    def test_get_dealt_trans_no_contract(self):
        acc = _make_account()
        mock_trans = ([{'exchange_tid': 't1', 'dealt_price': 50000}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_trans) as mock_call:
            result, err = _run(acc.get_dealt_trans())
        assert err is None
        call_args = mock_call.call_args
        assert 'contract' not in call_args[1]['params']

    def test_get_dealt_trans_with_contract(self):
        acc = _make_account()
        mock_trans = ([{'exchange_tid': 't1'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_trans) as mock_call:
            result, err = _run(acc.get_dealt_trans(con='binance/btc.usdt'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['contract'] == 'binance/btc.usdt'

    def test_get_dealt_trans_from_db(self):
        acc = _make_account()
        mock_trans = ([{'exchange_tid': 't1'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_trans) as mock_call:
            result, err = _run(acc.get_dealt_trans_from_db(con='binance/btc.usdt'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['helper'] == 'db'

    def test_get_dealt_trans_empty(self):
        acc = _make_account()
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=([], None)):
            result, err = _run(acc.get_dealt_trans(con='binance/btc.usdt'))
        assert err is None
        assert result == []


# ---------------------------------------------------------------------------
# Withdraw / Deposit tests
# ---------------------------------------------------------------------------

class TestWithdrawDeposit:
    def test_post_withdraw(self):
        acc = _make_account()
        mock_response = ({'exchange_wid': 'w123'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.post_withdraw(
                currency='btc', amount=0.1, address='1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa'
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['currency'] == 'btc'
        assert call_data['amount'] == 0.1

    def test_post_withdraw_with_fee_and_options(self):
        acc = _make_account()
        mock_response = ({'exchange_wid': 'w456'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.post_withdraw(
                currency='eth', amount=1.0, address='0xabc123',
                fee=0.01, client_wid='my_wid', options={'chain': 'erc20'}
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['fee'] == 0.01
        assert call_data['client_wid'] == 'my_wid'

    def test_cancel_withdraw_use_exchange_wid(self):
        acc = _make_account()
        mock_response = ({'status': 'cancelled'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_withdraw_use_exchange_wid('exg_w1'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['exchange_wid'] == 'exg_w1'

    def test_cancel_withdraw_use_client_wid(self):
        acc = _make_account()
        mock_response = ({'status': 'cancelled'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.cancel_withdraw_use_client_wid('cli_w1'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['client_wid'] == 'cli_w1'

    def test_get_withdraw_use_exchange_wid(self):
        acc = _make_account()
        mock_response = ({'status': 'completed', 'amount': 0.1}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.get_withdraw_use_exchange_wid('exg_w1'))
        assert err is None
        assert result['status'] == 'completed'

    def test_get_withdraw_use_client_wid(self):
        acc = _make_account()
        mock_response = ({'status': 'pending'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.get_withdraw_use_client_wid('cli_w1'))
        assert err is None

    def test_get_deposit_list(self):
        acc = _make_account()
        mock_response = ([{'amount': 1.0, 'currency': 'btc'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.get_deposit_list(currency='btc'))
        assert err is None
        call_args = mock_call.call_args
        assert call_args[1]['params']['currency'] == 'btc'

    def test_get_deposit_addr_list(self):
        acc = _make_account()
        mock_response = ([{'address': '0xabc', 'currency': 'eth'}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.get_deposit_addr_list(currency='eth'))
        assert err is None


# ---------------------------------------------------------------------------
# Borrow / Repay / Margin transfer tests
# ---------------------------------------------------------------------------

class TestMarginOperations:
    def test_borrow(self):
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_response = ({'loan_id': 'loan_1'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.borrow(currency='usdt', amount=1000))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['currency'] == 'usdt'
        assert call_data['amount'] == 1000
        assert call_data['contract'] == 'huobip/btc.usdt'

    def test_borrow_with_explicit_contract(self):
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_response = ({'loan_id': 'loan_2'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.borrow(currency='btc', amount=0.1, contract='huobip/eth.usdt'))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['contract'] == 'huobip/eth.usdt'

    def test_repay(self):
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.repay(exchange_loan_id='loan_1', currency='usdt', amount=1000))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['exchange_loan_id'] == 'loan_1'

    def test_margin_transfer_in(self):
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.margin_transfer_in(currency='usdt', amount=5000))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['target'] == 'margin'
        assert call_data['contract'] == 'huobip/btc.usdt'

    def test_margin_transfer_out(self):
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_response = ({'status': 'success'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.margin_transfer_out(currency='usdt', amount=3000))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['target'] == 'spot'

    def test_get_loan_records(self):
        acc = _make_account('huobip/test_user/btc.usdt')
        mock_response = ([{'loan_id': 'l1', 'amount': 1000}], None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.get_loan_records())
        assert err is None
        assert len(result) == 1


# ---------------------------------------------------------------------------
# api_call method tests
# ---------------------------------------------------------------------------

class TestApiCall:
    def test_api_call_invalid_method(self):
        acc = _make_account()
        with pytest.raises(Exception, match='Invalid http method'):
            _run(acc.api_call('PUT', '/orders'))

    def test_api_call_get_uses_correct_func(self):
        acc = _make_account()
        mock_session = MagicMock()
        mock_session.get = MagicMock()
        acc.session = mock_session
        with patch('onetoken.account.autil.http_go', new_callable=AsyncMock, return_value=({'ok': True}, None)) as mock_http:
            result, err = _run(acc.api_call('get', '/info'))
        assert err is None
        # Verify http_go was called with session.get
        assert mock_http.call_args[0][0] == mock_session.get

    def test_api_call_post_uses_correct_func(self):
        acc = _make_account()
        mock_session = MagicMock()
        mock_session.post = MagicMock()
        acc.session = mock_session
        with patch('onetoken.account.autil.http_go', new_callable=AsyncMock, return_value=({'ok': True}, None)) as mock_http:
            result, err = _run(acc.api_call('post', '/orders', data={'price': 100}))
        assert mock_http.call_args[0][0] == mock_session.post

    def test_api_call_delete_uses_correct_func(self):
        acc = _make_account()
        mock_session = MagicMock()
        mock_session.delete = MagicMock()
        acc.session = mock_session
        with patch('onetoken.account.autil.http_go', new_callable=AsyncMock, return_value=({'ok': True}, None)) as mock_http:
            result, err = _run(acc.api_call('delete', '/orders'))
        assert mock_http.call_args[0][0] == mock_session.delete

    def test_api_call_patch_uses_correct_func(self):
        acc = _make_account()
        mock_session = MagicMock()
        mock_session.patch = MagicMock()
        acc.session = mock_session
        with patch('onetoken.account.autil.http_go', new_callable=AsyncMock, return_value=({'ok': True}, None)) as mock_http:
            result, err = _run(acc.api_call('patch', '/orders'))
        assert mock_http.call_args[0][0] == mock_session.patch


# ---------------------------------------------------------------------------
# Info model tests
# ---------------------------------------------------------------------------

class TestInfoModel:
    def test_info_balance(self):
        data = {'balance': 12345.67, 'position': []}
        info = Info(data)
        assert info.balance == 12345.67

    def test_info_get_total_amount_existing(self):
        data = {
            'balance': 10000,
            'position': [
                {'contract': 'btc', 'total_amount': 1.5},
                {'contract': 'eth', 'total_amount': 20.0},
            ]
        }
        info = Info(data)
        assert info.get_total_amount('btc') == 1.5
        assert info.get_total_amount('eth') == 20.0

    def test_info_get_total_amount_missing(self):
        data = {'balance': 10000, 'position': []}
        info = Info(data)
        assert info.get_total_amount('btc') == 0.0

    def test_info_repr(self):
        data = {'balance': 100, 'position': []}
        info = Info(data)
        r = repr(info)
        assert '100' in r

    def test_info_get_margin_acc_info(self):
        data = {
            'balance': 100000.0,
            'position': [
                {
                    'contract': 'btc.usdt',
                    'total_amount': 1.0,
                    'market_value': 50000.0,
                    'value_cny': 350000.0,
                    'value_cny_base': 50000.0,
                    'value_cny_coin': 300000.0,
                    'market_value_coin': 45000.0,
                    'market_value_base': 5000.0,
                    'amount_coin': 1.0,
                    'available_coin': 0.8,
                    'frozen_coin': 0.2,
                    'loan_coin': 0.0,
                    'amount_base': 5000.0,
                    'available_base': 4000.0,
                    'frozen_base': 1000.0,
                    'loan_base': 0.0,
                    'risk_rate': 2.5,
                }
            ]
        }
        info = Info(data)
        margin_info = info.get_margin_acc_info('btc.usdt')
        assert margin_info is not None
        assert isinstance(margin_info, Info)
        assert margin_info.data['balance'] == 350000.0
        assert margin_info.data['risk_rate'] == 2.5
        assert len(margin_info.data['position']) == 2

    def test_info_get_margin_acc_info_missing(self):
        data = {'balance': 100, 'position': []}
        info = Info(data)
        assert info.get_margin_acc_info('btc.usdt') is None

    def test_info_position_dict(self):
        data = {
            'balance': 5000,
            'position': [
                {'contract': 'btc', 'total_amount': 0.1},
                {'contract': 'eth', 'total_amount': 5.0},
            ]
        }
        info = Info(data)
        assert 'btc' in info.position_dict
        assert 'eth' in info.position_dict
        assert info.position_dict['btc']['total_amount'] == 0.1


# ---------------------------------------------------------------------------
# Order model tests
# ---------------------------------------------------------------------------

class TestOrderModel:
    def test_order_statuses(self):
        assert Order.BUY == 'b'
        assert Order.SELL == 's'
        assert Order.PENDING in Order.ACTIVE_STATUS
        assert Order.DEALT in Order.END_STATUSES
        assert Order.WITHDRAWN in Order.END_STATUSES
        assert Order.PART_DEAL_PENDING in Order.ACTIVE_STATUS
        assert Order.WAITING in Order.ACTIVE_STATUS
        assert Order.ERROR_ORDER in Order.END_STATUSES

    def test_order_from_dict(self):
        dct = {
            'contract': 'binance/btc.usdt',
            'entrust_price': 50000,
            'average_dealt_price': 49999,
            'bs': 'b',
            'entrust_amount': 0.1,
            'entrust_time': '2024-01-01T00:00:00Z',
            'account': 'binance/test',
            'last_update': '2024-01-01T00:00:01Z',
            'exchange_oid': 'exg_001',
            'client_oid': 'cli_001',
            'status': 'dealt',
            'version': 3,
            'dealt_amount': 0.1,
            'last_dealt_amount': 0.05,
            'commission': 0.0001,
            'tags': {'strategy': 'grid'},
            'options': {},
            'comment': 'test order'
        }
        order = Order.from_dict(dct)
        assert order.contract_symbol == 'binance/btc.usdt'
        assert order.entrust_price == 50000
        assert order.bs == 'b'
        assert order.entrust_amount == 0.1
        assert order.exchange_oid == 'exg_001'
        assert order.client_oid == 'cli_001'
        assert order.status == 'dealt'
        assert order.dealt_amount == 0.1
        assert order.commission == 0.0001
        assert order.tags == {'strategy': 'grid'}

    def test_order_str_with_entrust_time(self):
        dct = {
            'contract': 'binance/btc.usdt',
            'entrust_price': 50000,
            'average_dealt_price': 50000,
            'bs': 'b',
            'entrust_amount': 0.1,
            'entrust_time': '2024-01-01T12:00:00Z',
            'account': 'binance/test',
            'last_update': '2024-01-01T12:00:01Z',
            'exchange_oid': 'exg_001',
            'client_oid': 'cli_001_abcdef',
            'status': 'dealt',
            'version': 1,
            'dealt_amount': 0.1,
        }
        order = Order.from_dict(dct)
        s = str(order)
        assert 'binance/btc.usdt' in s
        assert 'dealt' in s

    def test_order_repr(self):
        dct = {
            'contract': 'binance/eth.usdt',
            'entrust_price': 3000,
            'bs': 's',
            'entrust_amount': 1.0,
            'entrust_time': '2024-06-15T10:00:00Z',
            'account': 'binance/test',
            'last_update': '2024-06-15T10:00:01Z',
            'exchange_oid': 'exg_002',
            'client_oid': 'cli_002_ghijkl',
            'status': 'pending',
            'version': 0,
        }
        order = Order.from_dict(dct)
        assert repr(order) == str(order)

    def test_order_all_statuses_combined(self):
        """Verify ALL_STATUSES is the union of ACTIVE_STATUS and END_STATUSES."""
        assert set(Order.ALL_STATUSES) == set(Order.ACTIVE_STATUS) | set(Order.END_STATUSES)

    def test_order_buy_sell_assertion(self):
        """Order constructor should assert bs is 'b' or 's'."""
        with pytest.raises(AssertionError):
            Order(
                contract_symbol='binance/btc.usdt',
                entrust_price=50000,
                bs='x',  # invalid
                entrust_amount=0.1,
            )


# ---------------------------------------------------------------------------
# Different exchange scenarios
# ---------------------------------------------------------------------------

class TestDifferentExchanges:
    def test_bitmex_account(self):
        acc = _make_account('bitmex/my_account')
        assert acc.exchange == 'bitmex'
        assert acc.name == 'my_account'

    def test_okex_account(self):
        acc = _make_account('okex/demo1')
        assert acc.exchange == 'okex'
        assert acc.name == 'demo1'

    def test_huobip_account(self):
        acc = _make_account('huobip/mock-demo')
        assert acc.exchange == 'huobip'
        assert acc.name == 'mock-demo'

    def test_place_order_on_futures_exchange(self):
        """Simulate placing an order on a futures exchange like bitmex."""
        acc = _make_account('bitmex/my_account')
        mock_response = ({'exchange_oid': 'bitmex_exg_1'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response) as mock_call:
            result, err = _run(acc.place_order(
                con='bitmex/btc.usd', price=50000, bs='b', amount=100,
                options={'close': True}
            ))
        assert err is None
        call_data = mock_call.call_args[1]['data']
        assert call_data['contract'] == 'bitmex/btc.usd'
        assert call_data['options'] == {'close': True}

    def test_place_order_on_spot_exchange(self):
        """Simulate placing a spot order on binance."""
        acc = _make_account('binance/my_account')
        mock_response = ({'exchange_oid': 'binance_exg_1'}, None)
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
            result, err = _run(acc.place_order(
                con='binance/eth.btc', price=0.065, bs='b', amount=10
            ))
        assert err is None
        assert result['exchange_oid'] == 'binance_exg_1'


# ---------------------------------------------------------------------------
# Error handling / edge cases
# ---------------------------------------------------------------------------

class TestErrorHandling:
    def test_http_error_str(self):
        err = HTTPError(HTTPError.TIMEOUT, 'connection timed out')
        assert 'TIMEOUT' in str(err)
        assert 'connection timed out' in str(err)

    def test_http_error_4xx(self):
        err = HTTPError(HTTPError.RESPONSE_4XX, 'Not found')
        assert err.code == HTTPError.RESPONSE_4XX

    def test_http_error_5xx(self):
        err = HTTPError(HTTPError.RESPONSE_5XX, 'Server error')
        assert err.code == HTTPError.RESPONSE_5XX

    def test_http_error_not_json(self):
        err = HTTPError(HTTPError.NOT_JSON, '<html>error</html>')
        assert err.code == HTTPError.NOT_JSON

    def test_place_order_returns_error_tuple(self):
        """Ensure that when api_call returns an error, place_order propagates it."""
        acc = _make_account()
        mock_error = HTTPError(HTTPError.HTTP_ERROR, 'Connection refused')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=50000, bs='b', amount=0.01
            ))
        assert result is None
        assert err.code == HTTPError.HTTP_ERROR

    def test_get_info_timeout_handling(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.TIMEOUT, '')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            info, err = _run(acc.get_info(timeout=1))
        assert info is None
        assert err.code == HTTPError.TIMEOUT

    def test_cancel_all_server_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_5XX, 'Exchange unavailable')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.cancel_all())
        assert result is None
        assert err.code == HTTPError.RESPONSE_5XX

    def test_amend_order_server_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.RESPONSE_5XX, 'Gateway timeout')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.amend_order_use_exchange_oid('exg1', 100, 1))
        assert result is None
        assert err.code == HTTPError.RESPONSE_5XX

    def test_get_dealt_trans_error(self):
        acc = _make_account()
        mock_error = HTTPError(HTTPError.HTTP_ERROR, 'Network error')
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(None, mock_error)):
            result, err = _run(acc.get_dealt_trans())
        assert result is None
        assert err is not None


# ---------------------------------------------------------------------------
# Market condition simulation tests
# ---------------------------------------------------------------------------

class TestMarketConditions:
    def test_high_volatility_rapid_orders(self):
        """Simulate placing multiple orders rapidly during high volatility."""
        acc = _make_account()
        orders_placed = []
        for i in range(5):
            price = 50000 + (i * 100)  # Rapidly changing prices
            mock_response = ({'exchange_oid': f'exg_vol_{i}', 'price': price}, None)
            with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=mock_response):
                result, err = _run(acc.place_order(
                    con='binance/btc.usdt', price=price, bs='b', amount=0.01
                ))
            assert err is None
            orders_placed.append(result)
        assert len(orders_placed) == 5

    def test_order_partially_filled(self):
        """Simulate getting info about a partially filled order."""
        acc = _make_account()
        partial_order = [{
            'exchange_oid': 'exg_partial',
            'status': 'part-deal-pending',
            'entrust_amount': 1.0,
            'dealt_amount': 0.3,
        }]
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(partial_order, None)):
            result, err = _run(acc.get_order_use_exchange_oid('exg_partial'))
        assert err is None
        assert result[0]['status'] == 'part-deal-pending'
        assert result[0]['dealt_amount'] == 0.3

    def test_order_fully_dealt(self):
        """Simulate getting a fully dealt order."""
        acc = _make_account()
        dealt_order = [{
            'exchange_oid': 'exg_dealt',
            'status': 'dealt',
            'entrust_amount': 1.0,
            'dealt_amount': 1.0,
        }]
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(dealt_order, None)):
            result, err = _run(acc.get_order_use_exchange_oid('exg_dealt'))
        assert err is None
        assert result[0]['status'] == 'dealt'
        assert result[0]['dealt_amount'] == result[0]['entrust_amount']

    def test_order_withdrawn(self):
        """Simulate an order that was cancelled/withdrawn."""
        acc = _make_account()
        withdrawn_order = [{
            'exchange_oid': 'exg_withdrawn',
            'status': 'withdrawn',
            'entrust_amount': 1.0,
            'dealt_amount': 0.0,
        }]
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(withdrawn_order, None)):
            result, err = _run(acc.get_order_use_exchange_oid('exg_withdrawn'))
        assert err is None
        assert result[0]['status'] == 'withdrawn'

    def test_account_with_large_position(self):
        """Simulate an account with a very large position (whale account)."""
        acc = _make_account()
        mock_info = {
            'balance': 100000000.0,
            'cash': 50000000.0,
            'market_value': 50000000.0,
            'position': [
                {'contract': 'btc', 'total_amount': 1000.0, 'market_value': 50000000.0},
            ]
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        assert err is None
        assert info.get_total_amount('btc') == 1000.0

    def test_account_with_negative_pnl_position(self):
        """Simulate account info with negative PnL details in positions."""
        acc = _make_account()
        mock_info = {
            'balance': 8000.0,
            'cash': 3000.0,
            'market_value': 5000.0,
            'position': [
                {
                    'contract': 'btc',
                    'total_amount': 0.1,
                    'market_value': 5000.0,
                    'pl_coin': -0.01,  # negative profit
                },
            ]
        }
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_info, None)):
            info, err = _run(acc.get_info())
        assert err is None
        assert info.data['position'][0]['pl_coin'] == -0.01

    def test_mixed_active_and_ended_orders(self):
        """Simulate fetching a mix of active and ended orders."""
        acc = _make_account()
        mock_orders = [
            {'exchange_oid': 'o1', 'status': 'pending'},
            {'exchange_oid': 'o2', 'status': 'dealt'},
            {'exchange_oid': 'o3', 'status': 'part-deal-pending'},
            {'exchange_oid': 'o4', 'status': 'withdrawn'},
            {'exchange_oid': 'o5', 'status': 'error-order'},
        ]
        with patch.object(acc, 'api_call', new_callable=AsyncMock, return_value=(mock_orders, None)):
            result, err = _run(acc.get_order_list(state='all'))
        assert err is None
        assert len(result) == 5
        statuses = [o['status'] for o in result]
        active = [s for s in statuses if s in Order.ACTIVE_STATUS]
        ended = [s for s in statuses if s in Order.END_STATUSES]
        assert len(active) == 2  # pending, part-deal-pending
        assert len(ended) == 3  # dealt, withdrawn, error-order

    def test_place_buy_and_sell_same_contract(self):
        """Simulate placing both buy and sell orders on the same contract."""
        acc = _make_account()
        # Buy order
        with patch.object(acc, 'api_call', new_callable=AsyncMock,
                          return_value=({'exchange_oid': 'buy_1'}, None)):
            buy_result, buy_err = _run(acc.place_order(
                con='binance/btc.usdt', price=49000, bs='b', amount=0.1
            ))
        # Sell order
        with patch.object(acc, 'api_call', new_callable=AsyncMock,
                          return_value=({'exchange_oid': 'sell_1'}, None)):
            sell_result, sell_err = _run(acc.place_order(
                con='binance/btc.usdt', price=51000, bs='s', amount=0.1
            ))
        assert buy_err is None
        assert sell_err is None
        assert buy_result['exchange_oid'] != sell_result['exchange_oid']

    def test_place_order_at_extreme_price(self):
        """Simulate placing orders at extreme prices (very high / very low)."""
        acc = _make_account()
        # Very high price
        with patch.object(acc, 'api_call', new_callable=AsyncMock,
                          return_value=({'exchange_oid': 'high_price'}, None)) as mock_call:
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=1000000, bs='s', amount=0.001
            ))
        assert err is None
        assert mock_call.call_args[1]['data']['price'] == 1000000

        # Very low price
        with patch.object(acc, 'api_call', new_callable=AsyncMock,
                          return_value=({'exchange_oid': 'low_price'}, None)) as mock_call:
            result, err = _run(acc.place_order(
                con='binance/btc.usdt', price=0.01, bs='b', amount=100
            ))
        assert err is None
        assert mock_call.call_args[1]['data']['price'] == 0.01
