import asyncio
import logging
import os

import aiohttp
import onetoken as ot
import yaml
from onetoken import Account, log, util

demo_args = {
    'OT_KEY': '',
    'OT_SECRET': '',
    'account': 'huobip/mock-demo',
    'contract': 'huobip/btc.usdt',
}


def load_api_key_secret():
    path = os.path.expanduser('~/.onetoken/config.yml')
    if os.path.isfile(path):
        try:
            js = yaml.load(open(path).read())
            if 'ot_key' in js:
                return js['ot_key'], js['ot_secret']
            return js['api_key'], js['api_secret']
        except:
            log.exception('failed load api key/secret')
    return None, None


async def main():
    ot_key, ot_secret = load_api_key_secret()
    account = demo_args['account']
    if ot_key is None or ot_secret is None:
        file_path = '~/.onetoken/config.yml'
        try:
            config = yaml.load(open(os.path.expanduser(file_path)).read())
            if 'ot_key' in config:
                ot_key = config['ot_key']
                ot_secret = config['ot_secret']
                account = demo_args['account']
            else:
                ot_key = config['api_key']
                ot_secret = config['api_secret']
                account = demo_args['account']
        except:
            print('file not found: ', os.path.expanduser(file_path))
            print('input manually:')
            ot_key = input('ot-key: ')
            ot_secret = input('ot-secret: ')
            account = input('account: ')
    log.info('new account', account, ot_key[:5], ot_secret[:5])
    acc = Account(account, ot_key, ot_secret)
    log.info('Initialized account {}'.format(account))

    try:
        # 获取账号 info
        try:
            info, err = await acc.get_info()
            if err:
                log.warning('Get info failed.', err)
                return
            else:
                log.info(f'Account info: {info.data}')
        except Exception as e:
            log.exception(f'Unexpected error when getting account info: {e}')
            return

        # 根据 pos_symbol 获取账号持仓数量
        # 现货类似 btc, bch
        # 期货类似 btc.usd.q
        pos_symbol = 'btc'
        amount = info.get_total_amount(pos_symbol)
        log.info(f'Amount: {amount} {pos_symbol}')

        #测试用交易对，命名规则为 平台标识符/交易对(contract)
        contract_symbol_1 = 'huobip/btc.usdt'
        contract_symbol_2 = 'huobip/eth.usdt'

        # 下单
        order_1 = None
        try:
            order_1, err = await acc.place_order(con=contract_symbol_1, price=20000, bs='s', amount=0.01)
            if err:
                log.warning('Place order failed.', err)
            else:
                log.info(f'New order: {order_1}')
        except Exception as e:
            log.exception(f'Unexpected error when placing order for {contract_symbol_1}: {e}')

        client_oid = util.rand_client_oid(contract_symbol_2)  # client oid 为预设下单 id，方便策略后期跟踪
        log.info(f'Random client_oid: {client_oid}')

        order_2 = None
        try:
            order_2, err = await acc.place_order(con=contract_symbol_2, price=10000, bs='s', amount=1.3, client_oid=client_oid)
            if err:
                log.warning('Place order failed.', err)
            else:
                log.info(f'New order: {order_2}')
        except Exception as e:
            log.exception(f'Unexpected error when placing order for {contract_symbol_2}: {e}')

        # 根据contract和state获取订单列表, 此处获取的是active状态的订单列表
        try:
            o_list, err = await acc.get_order_list(contract=contract_symbol_1, state='active')
            if err:
                log.warning('Get active order list failed.', err)
            else:
                log.info(f'Active order list: {o_list}')
        except Exception as e:
            log.exception(f'Unexpected error when getting active order list: {e}')

        # 用get_pending_list方法可以更快捷地获取active状态的订单列表
        try:
            p_list, err = await acc.get_pending_list(contract=contract_symbol_2)
            if err:
                log.warning('Get pending list failed.', err)
            else:
                log.info(f'Pending list: {p_list}')
        except Exception as e:
            log.exception(f'Unexpected error when getting pending list: {e}')

        # Guard access to exchange_oid - only proceed if orders were placed successfully
        if order_1 is None or order_2 is None:
            log.warning('Skipping order detail queries because one or more orders failed to place.')
        else:
            exchange_oid_1 = order_1['exchange_oid']
            exchange_oid_2 = order_2['exchange_oid']

            # 通过exchange_oid获取order_1的订单详情
            try:
                o_info_1, err = await acc.get_order_use_exchange_oid(exchange_oid_1)
                if err:
                    log.warning('Get order info by exchange_oid failed.', err)
                else:
                    log.info(f'Order info by exchange_oid: {o_info_1}')
            except Exception as e:
                log.exception(f'Unexpected error when getting order by exchange_oid: {e}')

            # 可以输入多个exchange_oid并且用逗号分割,以实现批量查询
            try:
                o_info_bulk, err = await acc.get_order_use_exchange_oid(','.join([exchange_oid_1, exchange_oid_2]))
                if err:
                    log.warning('Get order info by exchange_oid failed.', err)
                else:
                    log.info(f'Order info by exchange_oid: {o_info_bulk}')
            except Exception as e:
                log.exception(f'Unexpected error when getting bulk order info by exchange_oid: {e}')

            # 通过client_oid获取order_2的订单详情
            try:
                o_info_2, err = await acc.get_order_use_client_oid(client_oid)
                if err:
                    log.warning('Get order info by client_oid failed.', err)
                else:
                    log.info(f'Order info by client_oid: {o_info_2}')
            except Exception as e:
                log.exception(f'Unexpected error when getting order by client_oid: {e}')

            # 通过exchange_oid撤单
            try:
                res, err = await acc.cancel_use_exchange_oid(exchange_oid_1)
                if err:
                    log.warning('Cancel order by exchange_oid failed.', err)
                else:
                    log.info(f'Canceled order by exchange_oid: {res}')
            except Exception as e:
                log.exception(f'Unexpected error when canceling order by exchange_oid: {e}')

            # 通过client_oid撤单
            try:
                res, err = await acc.cancel_use_client_oid(client_oid)
                if err:
                    log.warning('Cancel order by client_oid failed.', err)
                else:
                    log.info(f'Canceled order by client_oid: {res}')
            except Exception as e:
                log.exception(f'Unexpected error when canceling order by client_oid: {e}')

        # 根据contract和state获取历史订单列表
        try:
            o_list, err = await acc.get_order_list(contract=contract_symbol_1, state='end')
            if err:
                log.warning('Get order history failed.', err)
            else:
                log.info(f'Order history: {o_list}')
        except Exception as e:
            log.exception(f'Unexpected error when getting order history for {contract_symbol_1}: {e}')

        try:
            o_list, err = await acc.get_order_list(contract=contract_symbol_2, state='end')
            if err:
                log.warning('Get order history failed.', err)
            else:
                log.info(f'Order history: {o_list}')
        except Exception as e:
            log.exception(f'Unexpected error when getting order history for {contract_symbol_2}: {e}')

        # 继续下单
        try:
            order_more, err = await acc.place_order(con=contract_symbol_1, price=20000, bs='s', amount=0.1)
            if err:
                log.warning('Place order failed.', err)
            else:
                log.info(f'New order: {order_more}')
        except Exception as e:
            log.exception(f'Unexpected error when placing additional order: {e}')

        # 下单收到返回后撤单
        try:
            res, err = await acc.place_and_cancel(con=contract_symbol_1, price=20000, bs='s', amount=0.01, sleep=2)
            if err:
                log.warning('Place and cancel order failed.', err)
            else:
                log.info(f'Place and cancel order result: {res}')
        except Exception as e:
            log.exception(f'Unexpected error when placing and canceling order: {e}')

        # 撤掉指定contract的所有订单
        try:
            res, err = await acc.cancel_all(contract=contract_symbol_1)
            if err:
                log.warning('Cancel all orders failed.', err)
            else:
                log.info(f'Cancel all orders result: {res}')
        except Exception as e:
            log.exception(f'Unexpected error when canceling all orders for {contract_symbol_1}: {e}')

        try:
            res, err = await acc.cancel_all(contract=contract_symbol_2)
            if err:
                log.warning('Cancel all orders failed.', err)
            else:
                log.info(f'Cancel all orders result: {res}')
        except Exception as e:
            log.exception(f'Unexpected error when canceling all orders for {contract_symbol_2}: {e}')

        # 从交易所获取指定contract的成交单 dealt transactions
        try:
            res, err = await acc.get_dealt_trans(con=contract_symbol_1)
            if err:
                log.warning('Get dealt trans list failed.', err)
            else:
                log.info(f'Dealt trans list  result: {res}')
        except Exception as e:
            log.exception(f'Unexpected error when getting dealt transactions for {contract_symbol_1}: {e}')

        # 获取指定contract的历史成交单 trans_list
        try:
            res, err = await acc.get_dealt_trans_from_db(con=contract_symbol_1)
            if err:
                log.warning('Get dealt trans list from db failed.', err)
            else:
                log.info(f'Dealt trans list from db result: {res}')
        except Exception as e:
            log.exception(f'Unexpected error when getting dealt transactions from db for {contract_symbol_1}: {e}')

        # 根据contract和state获取历史订单列表
        try:
            o_list, err = await acc.get_order_list_from_db(contract=contract_symbol_1, state='end')
            if err:
                log.warning('Get order history from db failed.', err)
            else:
                log.info(f'Order history from db: {o_list}')
        except Exception as e:
            log.exception(f'Unexpected error when getting order history from db for {contract_symbol_1}: {e}')

        try:
            o_list, err = await acc.get_order_list_from_db(contract=contract_symbol_2, state='end')
            if err:
                log.warning('Get order history from db failed.', err)
            else:
                log.info(f'Order history from db: {o_list}')
        except Exception as e:
            log.exception(f'Unexpected error when getting order history from db for {contract_symbol_2}: {e}')

    except Exception as e:
        log.exception(f'Fatal error in main: {e}')
    finally:
        acc.close()


if __name__ == '__main__':
    ot.log_level(logging.INFO)
    print('ots folder', ot)
    print('ots version', ot.__version__)
    print('aiohttp version', aiohttp.__version__)
    # change host example, only for advanced user.
    # DO NOT use it when your server is in China
    # ot.Config.change_host('1token.trade/api/', 'api.1token.trade/')
    asyncio.get_event_loop().run_until_complete(main())
