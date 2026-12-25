from django.conf import settings
from django.db import models
from django.urls import reverse


class Checklist(models.Model):
    """One person going through one guide: their answers and what they have done.

    The steps themselves are not stored. They are computed from the guide each
    time, so a corrected guide reaches everybody who already has a list.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="checklists")
    guide = models.SlugField(help_text='Slug of a guide in guides/content/events, e.g. "kupuje-auto".')
    # Answers to the guide's own questions and a copy of the profile from when the list was made.
    answers = models.JSONField(default=dict, blank=True)
    done = models.JSONField(default=list, blank=True, help_text="Ids of the finished steps.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.guide} ({self.user})"

    def get_absolute_url(self):
        return reverse("guides:checklist", args=[self.pk])
