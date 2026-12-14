from django.urls import re_path
from api.user_data.data_views import UserDataConsumer
from api.livechat_consumers import AgentChatConsumer, VisitorChatConsumer
from crypto_payments.consumers import CryptoPaymentConsumer

websocket_urlpatterns = [
    re_path(r"ws/user_data/$", UserDataConsumer.as_asgi()),
    re_path(r"ws/livechat/agent/$", AgentChatConsumer.as_asgi()),
    re_path(r"ws/livechat/visitor/(?P<store_slug>[^/]+)/(?P<session_id>[^/]+)/$", VisitorChatConsumer.as_asgi()),
    re_path(r"ws/v2/store/payment/(?P<payment_id>[^/]+)/$", CryptoPaymentConsumer.as_asgi()),
]
