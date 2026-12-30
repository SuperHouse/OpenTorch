from django import forms

from .models import MAX_ZONE_W, ZONES, DeviceSettings, ElectricityPrice, timezone_choices


PRICE_INPUT = {'class': 'form-control', 'step': '0.0001', 'min': '0'}


class DeviceSettingsForm(forms.ModelForm):
    # Declared here, so that the machine's zone list stays out of the model and the migrations
    # (see timezone_choices()).
    timezone = forms.ChoiceField(label='Time zone', choices=timezone_choices, help_text=DeviceSettings._meta.get_field('timezone').help_text, widget=forms.Select(attrs={'class': 'form-select'}))

    # The price now. A change makes a new row in the price list (ElectricityPrice).
    electricity_price = forms.DecimalField(
        label='Electricity price ($/kWh)', required=False, min_value=0, max_digits=7, decimal_places=4,
        widget=forms.NumberInput(attrs=PRICE_INPUT),
        help_text='For example 0.32. A new price applies from now on: earlier sessions keep their '
                  'cost. The first price applies to all earlier sessions. Leave blank to show no cost.')

    class Meta:
        model = DeviceSettings
        fields = ['profile_sync_interval', 'belt_mm_per_min_per_hz', 'base_load_w',
                  'timezone', 'ready_chime', 'fault_chime']
        widgets = {
            'profile_sync_interval': forms.Select(attrs={'class': 'form-select'}),
            'belt_mm_per_min_per_hz': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0'}),
            'base_load_w': forms.NumberInput(attrs={'class': 'form-control', 'step': '1', 'min': '0'}),
            'ready_chime': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'fault_chime': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['electricity_price'].initial = ElectricityPrice.current()
        # One field for each zone, kept together in the model's zone_watts list
        from operator_view.layout import zone_tiles
        tiles = zone_tiles()
        position = {t['zone']: t['label'] for t in tiles['top'] + tiles['bottom']}
        for n in range(1, ZONES + 1):
            label = f'Z{n} · {position[n]}' if n in position else f'Z{n}'
            self.fields[f'zone_{n}_w'] = forms.IntegerField(
                label=label, min_value=0, max_value=MAX_ZONE_W,
                initial=self.instance.zone_watts[n - 1] if n <= len(self.instance.zone_watts) else 0,
                widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '1'}))

    def zone_watt_fields(self):
        return [self[f'zone_{n}_w'] for n in range(1, ZONES + 1)]

    def save(self, commit=True):
        self.instance.zone_watts = [self.cleaned_data[f'zone_{n}_w'] for n in range(1, ZONES + 1)]
        obj = super().save(commit)
        if 'electricity_price' in self.changed_data:
            ElectricityPrice.set_now(self.cleaned_data['electricity_price'])
        return obj

    def clean_belt_mm_per_min_per_hz(self):
        value = self.cleaned_data['belt_mm_per_min_per_hz']
        if value is not None and value <= 0:
            raise forms.ValidationError('Give a speed above 0, or leave it blank.')
        return value


class PriceForm(forms.ModelForm):
    class Meta:
        model = ElectricityPrice
        fields = ['from_dt', 'price']
        widgets = {
            'from_dt': forms.DateTimeInput(format='%Y-%m-%dT%H:%M', attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'price': forms.NumberInput(attrs=PRICE_INPUT),
        }

    def clean_price(self):
        value = self.cleaned_data['price']
        if value is not None and value < 0:
            raise forms.ValidationError('Give a price of 0 or more, or leave it blank.')
        return value


class BasePriceFormSet(forms.BaseModelFormSet):
    def clean(self):
        super().clean()     # refuses the same time twice
        no_time = [f for f in self.forms if hasattr(f, 'cleaned_data') and not self._should_delete_form(f)
                   and (f.instance.pk or f.has_changed()) and f.cleaned_data.get('from_dt') is None
                   and 'from_dt' not in f.errors]
        if len(no_time) > 1:
            raise forms.ValidationError('Only one price can have no time. Give the others a time.')


PriceFormSet = forms.modelformset_factory(ElectricityPrice, form=PriceForm, formset=BasePriceFormSet,
                                          extra=1, can_delete=True)
