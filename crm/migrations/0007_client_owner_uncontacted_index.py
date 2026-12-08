from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0006_activity_type_date_index'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='client',
            index=models.Index(
                fields=['owner', '-created_at'],
                condition=models.Q(uncontacted=True),
                name='client_owner_uncontacted_idx',
            ),
        ),
    ]
