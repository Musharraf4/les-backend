<!-- virtual env setup -->
python3 -m venv my_env
source v_env/bin/activate

<!-- installed django & djangorestframework -->
pip --version pip 22.0.2
pip install django
django-admin --version 5.2.5
pip install djangorestframework
django-admin startproject introact_backend
cd introact_backend

<!-- start the server  -->
python manage.py runserver

<!-- setup postgres configurations  -->
pip install psycopg2-binary
sudo -u postgres psql
----
CREATE DATABASE introact_db;
CREATE USER admin_123 WITH PASSWORD 'admin_123';
GRANT ALL PRIVILEGES ON DATABASE introact_db TO admin_123;
----

<!-- set custom user with email  -->
python manage.py startapp users
create managers.py & userModel to define CustomUser and override superUser with CustomUser
in settings.py add -> AUTH_USER_MODEL = "users.CustomUser"

<!-- postgres-db settings  -->
set database in settings.py
migrate the changes--
python manage.py migrate
python manage.py dbshell (to confirm, If it connects and you see mydb=# (Postgres shell))
<!-- create & check db -->
sudo -u postgres createdb introact
sudo -u postgres psql -c "\l"
<!-- created superuser admin  -->
python manage.py createsuperuser (admin@admin.com,admin)
<!-- created env for db credentials -->
pip install python-decouple (read configs from created .env) 
<!-- env -->
db=introact password=admin_123 user=admin_1
set db with configs in settings.py 

addition commands

<!-- to open as admin_1 role -->
psql -U admin_1 -d introact -h localhost -W
<!-- postgress commands -->
ALTER USER admin_1 WITH PASSWORD 'admin_1';

<!-- other commands -->
pip install django-cors-headers
pip install boto3 django-storages
pip install pandas
python manage.py create_file --rows 1000 --format csv --missing-prob 0