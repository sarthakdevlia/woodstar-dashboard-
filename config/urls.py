from django.contrib.auth import views as auth_views
from django.urls import include, path

from jobs import api, views

api_v1 = [
    path("state/", api.state),
    path("jobs/", api.jobs),
    path("jobs/<int:number>/", api.job),
    path("jobs/<int:number>/stages/<str:stage>/", api.job_stage),
    path("jobs/<int:number>/messages/", api.job_message),
    path("items/<int:item_id>/source/", api.item_source),
    path("jobs/<int:number>/deliveries/", api.job_deliveries),
    path("deliveries/<int:delivery_id>/", api.delivery),
    path("suppliers/", api.suppliers),
    path("suppliers/<int:supplier_id>/", api.supplier),
    path("purchases/", api.purchases),
    path("purchases/<int:purchase_id>/", api.purchase),
    path("purchases/<int:purchase_id>/received/", api.purchase_received),
    path("roster/", api.roster),
    path("roster/sent/", api.roster_sent),
    path("roster/auto/", api.roster_auto),
    path("templates/<str:key>/<str:lang>/", api.template),
    path("whatsapp/templates/<str:key>/<str:lang>/submit/", api.whatsapp_submit),
    path("whatsapp/refresh/", api.whatsapp_refresh),
    path("whatsapp/greetings/", api.whatsapp_greetings),
    path("customers/<str:phone>/", api.customer),
    path("reports/", api.report_summary),
    path("directory/", api.directory_list),
    path("directory/<str:phone>/", api.directory_entry),
    path("whatsapp/replies/", api.whatsapp_replies),
    path("chats/", api.chats_list),
    path("chats/<uuid:chat_id>/", api.chat_detail),
    path("chats/<uuid:chat_id>/reply/", api.chat_reply),
    path("staff/", api.staff),
    path("staff/<int:user_id>/", api.staff_member),
]

urlpatterns = [
    path("", views.app, name="app"),
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("t/<str:token>/", views.track, name="track"),
    path("reports/csv/", views.report_csv),
    path("board/csv/", views.board_csv),
    path("board/print/", views.board_print),
    path("reports/print/", views.report_print),
    path("webhooks/whatsapp/", views.whatsapp_webhook),
    path("hooks/order-status/", views.order_status_hook),
    path("healthz", views.healthz),
    path("api/v1/", include(api_v1)),
]
