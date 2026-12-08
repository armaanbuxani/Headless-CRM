from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0005_replay_activity_type'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='activity',
            index=models.Index(
                fields=['type', '-occurred_at'],
                name='activity_type_date_idx',
            ),
        ),
    ]
