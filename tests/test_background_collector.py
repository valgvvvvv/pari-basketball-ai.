import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import server


class BackgroundCollectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_collector_refresh_interval_is_30_seconds(self):
        self.assertEqual(server.LIVE_BACKGROUND_REFRESH_SECONDS, 30)
        with patch.object(server, '_refresh_live_snapshot', new=AsyncMock()), \
             patch.object(server.asyncio, 'sleep', new=AsyncMock(side_effect=asyncio.CancelledError())) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await server._live_snapshot_collector_loop()
        self.assertGreaterEqual(sleep.await_args.args[0], 20)
        self.assertLessEqual(sleep.await_args.args[0], 30)


if __name__ == '__main__':
    unittest.main()
