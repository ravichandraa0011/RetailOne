import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from django.core.asgi import get_asgi_application

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

env_file = backend_dir.parent / '.env'
if env_file.exists():
    load_dotenv(env_file)

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings.local')

application = get_asgi_application()
