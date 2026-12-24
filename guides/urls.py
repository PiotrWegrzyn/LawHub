from django.urls import path

from guides import views

app_name = "guides"

urlpatterns = [
    path("", views.home, name="home"),
    path("guides/<slug:slug>/", views.start, name="start"),
    path("lists/<int:pk>/", views.checklist, name="checklist"),
    path("lists/<int:pk>/answer/", views.answer, name="answer"),
    path("lists/<int:pk>/steps/<str:step_id>/", views.toggle_step, name="toggle_step"),
    path("lists/<int:pk>/delete/", views.delete_checklist, name="delete"),
    path("me/", views.me, name="me"),
    path("me/clear/", views.me_clear, name="me_clear"),
    path("me/<str:key>/", views.me_question, name="me_question"),
    path("law-status/", views.review, name="review"),
]
