from django.contrib import admin
from accounts.forms import ThrottledAdminAuthenticationForm

admin.site.login_form = ThrottledAdminAuthenticationForm
admin.site.site_header = "SkillSwap administration"
admin.site.site_title = "SkillSwap Admin"
admin.site.index_title = "Platform management"
