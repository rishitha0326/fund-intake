import os

from dotenv import load_dotenv

load_dotenv()

# Optional for now; later parts need it for extraction and chat.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")
