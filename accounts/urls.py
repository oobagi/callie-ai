from django.urls import path

from . import account_views, agent_views, member_views, settings_views, views

app_name = "accounts"

# /join/, /login/, /logout/ and the reset pages are in config/urls.py, under allauth's names.
urlpatterns = [
    path("", views.LandingView.as_view(), name="landing"),
    path("about/", views.AboutView.as_view(), name="about"),
    path("onboarding/", views.onboarding, name="onboarding"),
    path("onboarding/done/", views.onboarding_done, name="onboarding_done"),
    path("onboarding/<slug:step>/", views.onboarding_step, name="onboarding_step"),
    path("settings/", settings_views.settings_index, name="settings"),
    path("settings/theme/", settings_views.settings_theme, name="settings_theme"),
    path("settings/people/", settings_views.settings_people, name="settings_people"),
    path("settings/people/add/", settings_views.settings_person_add, name="settings_person_add"),
    path(
        "settings/people/<int:member_id>/", settings_views.settings_person, name="settings_person"
    ),
    path(
        "settings/people/<int:member_id>/remove/",
        settings_views.settings_person_remove,
        name="settings_person_remove",
    ),
    path("settings/email/", settings_views.settings_email, name="settings_email"),
    path("settings/email/sent/", settings_views.settings_email_sent, name="settings_email_sent"),
    path(
        "settings/email/confirm/<str:token>/",
        settings_views.settings_email_confirm,
        name="settings_email_confirm",
    ),
    path("settings/password/", settings_views.settings_password, name="settings_password"),
    path("settings/plan/", account_views.settings_plan, name="settings_plan"),
    path("settings/delete/", account_views.settings_delete, name="settings_delete"),
    path("settings/agents/", agent_views.settings_agents, name="settings_agents"),
    path(
        "settings/agents/<int:agent_id>/revoke/",
        agent_views.settings_agent_revoke,
        name="settings_agent_revoke",
    ),
    path("settings/members/invite/", member_views.settings_invite, name="settings_invite"),
    path(
        "settings/members/invites/<int:invite_id>/revoke/",
        member_views.settings_invite_revoke,
        name="settings_invite_revoke",
    ),
    path(
        "settings/members/<int:member_id>/role/",
        member_views.settings_member_role,
        name="settings_member_role",
    ),
    path(
        "settings/members/<int:member_id>/remove/",
        member_views.settings_member_remove,
        name="settings_member_remove",
    ),
    path("settings/members/leave/", member_views.settings_leave, name="settings_leave"),
    path("invite/<str:token>/", member_views.invite, name="invite"),
    path("settings/<slug:section>/", settings_views.settings_section, name="settings_section"),
    path("dev/components/", views.ComponentsView.as_view(), name="components"),
]
