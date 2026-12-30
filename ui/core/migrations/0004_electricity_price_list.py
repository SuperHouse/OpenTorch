from django.db import migrations, models


def keep_price(apps, schema_editor):
    """A price that was set before the list becomes its first row: it covers every session."""
    old = apps.get_model('core', 'DeviceSettings').objects.filter(electricity_price__isnull=False).first()
    if old:
        apps.get_model('core', 'ElectricityPrice').objects.create(from_dt=None, price=old.electricity_price)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0003_power_settings'),
    ]

    operations = [
        migrations.CreateModel(
            name='ElectricityPrice',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('from_dt', models.DateTimeField(blank=True, help_text='Blank: from the start, for every earlier session.', null=True, unique=True, verbose_name='From')),
                ('price', models.DecimalField(blank=True, decimal_places=4, help_text='Blank: no cost is shown.', max_digits=7, null=True, verbose_name='Price ($/kWh)')),
            ],
            options={
                'ordering': [models.OrderBy(models.F('from_dt'), nulls_first=True)],
            },
        ),
        migrations.RunPython(keep_price, migrations.RunPython.noop),
        migrations.RemoveField(model_name='devicesettings', name='electricity_price'),
    ]
