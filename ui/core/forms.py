from django import forms

from .models import DeviceSettings, timezone_choices


class DeviceSettingsForm(forms.ModelForm):
    # Declared here, so that the machine's zone list stays out of the model and the migrations
    # (see timezone_choices()).
    timezone = forms.ChoiceField(label='Time zone', choices=timezone_choices, help_text=DeviceSettings._meta.get_field('timezone').help_text, widget=forms.Select(attrs={'class': 'form-select'}))

    class Meta:
        model = DeviceSettings
        fields = ['profile_sync_interval', 'belt_mm_per_min_per_hz', 'timezone', 'ready_chime', 'fault_chime']
        widgets = {
            'profile_sync_interval': forms.Select(attrs={'class': 'form-select'}),
            'belt_mm_per_min_per_hz': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0'}),
            'ready_chime': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'fault_chime': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_belt_mm_per_min_per_hz(self):
        value = self.cleaned_data['belt_mm_per_min_per_hz']
        if value is not None and value <= 0:
            raise forms.ValidationError('Give a speed above 0, or leave it blank.')
        return value
