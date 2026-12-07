"""Adds the MOE training record delivery ledger."""
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('eox_nelp', '0021_learneremaillog'),
    ]

    operations = [
        migrations.CreateModel(
            name='MOETrainingRecordDelivery',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('national_id', models.CharField(help_text='The normalized national ID that was sent.', max_length=20)),
                ('course_id', models.CharField(help_text='The course the record belongs to.', max_length=255)),
                ('attempts', models.PositiveIntegerField(default=0, help_text='How many times this record has been claimed for a send.')),
                ('last_status_code', models.CharField(blank=True, help_text='HTTP status of the most recent answer, when known.', max_length=16, null=True)),
                ('last_response', models.TextField(blank=True, default='', help_text='The most recent answer, truncated.')),
                ('acknowledged', models.BooleanField(default=False, help_text='Whether the gateway has ever accepted this record.')),
                ('acknowledged_at', models.DateTimeField(blank=True, help_text='When the gateway first accepted this record.', null=True)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now, help_text='When this record was first seen.')),
                ('updated_at', models.DateTimeField(auto_now=True, help_text='When this record was last sent.')),
                ('user', models.ForeignKey(help_text='The account this record belongs to, for reporting only.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='moe_training_record_deliveries', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'MOE Training Record Delivery',
                'verbose_name_plural': 'MOE Training Record Deliveries',
                'unique_together': {('national_id', 'course_id')},
            },
        ),
    ]
