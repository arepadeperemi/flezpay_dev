"""API endpoints for supported crypto deposit wallet generation."""

import logging

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.functions import misc
from api.crypto.chain_config import ASSET_CHAINS
from api.crypto.wallet_generation import generate_wallet
from api.user_data.serializer import CryptoAssetsSerializer


logger = logging.getLogger(__name__)


class CryptoWallet(APIView):
    """List configured assets and create/retrieve a user's deposit address."""

    def get(self, request):
        from api.models import CryptoAssets

        assets = CryptoAssets.objects.all().prefetch_related("chains")
        serializer = CryptoAssetsSerializer(assets, many=True, context={"request": request})
        configured = {item["asset_id"].upper(): item for item in serializer.data}
        supported_chains = {
            asset: [
                {"id": chain, "name": config["name"]}
                for chain, config in chains.items()
            ]
            for asset, chains in ASSET_CHAINS.items()
        }
        defaults = {"USDC": "USD Coin", "USDT": "Tether USD"}
        for asset, chains in supported_chains.items():
            entry = configured.setdefault(
                asset,
                {"asset_id": asset, "name": defaults[asset], "icon": None, "chains": []},
            )
            existing_ids = {str(chain.get("id", "")).upper() for chain in entry["chains"]}
            entry["chains"].extend(chain for chain in chains if chain["id"] not in existing_ids)
        return Response({"status": True, "data": list(configured.values())})

    def post(self, request):
        try:
            user_id = misc.get_id(request)
        except Exception:
            return Response(
                {"status": False, "message": "Authentication required"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        if not misc.enforce_permissions(request, "manage_finances"):
            return Response(
                {"status": False, "message": "Access denied"},
                status=status.HTTP_403_FORBIDDEN,
            )

        asset = str(request.data.get("asset") or "").strip().upper()
        chain = str(request.data.get("chain") or "").strip()
        if not asset or not chain:
            return Response(
                {"status": False, "message": "Asset and chain are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = generate_wallet(user_id, asset, chain)

            return Response({"status": True, "data": result})
        except ValueError as exc:
            return Response(
                {"status": False, "message": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            # Do not send provider details, database values, or key material to clients.
            logger.exception("Crypto wallet generation failed for asset=%s chain=%s", asset, chain)
            return Response(
                {"status": False, "message": "Unable to generate wallet"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
