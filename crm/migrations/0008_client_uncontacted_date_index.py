from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0007_client_owner_uncontacted_index'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='client',
            index=models.Index(
                fields=['-created_at'],
                condition=models.Q(uncontacted=True),
                name='client_uncontacted_date_idx',
            ),
        ),
    ]
