"""Decoders for standard EVM ERC-20 transfer log events."""


def decode_transfer_log(log: dict) -> dict | None:
    """Decode a standard ERC-20 Transfer(address,address,uint256) event."""
    try:
        topics = log.get('topics', [])
        if len(topics) < 3:
            return None
        return {
            'from_address': '0x' + topics[1][-40:],
            'to_address': '0x' + topics[2][-40:],
            'amount_raw': int(log.get('data', '0x0'), 16),
            'tx_hash': str(log.get('transactionHash') or '').lower(),
            'block_number': int(log.get('blockNumber', '0x0'), 16),
            'log_index': int(log.get('logIndex', '0x0'), 16),
        }
    except (TypeError, ValueError, IndexError):
        return None
