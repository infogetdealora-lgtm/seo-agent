from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from app.db.session import Base, engine
from app.db import models  # noqa: F401 (register tables)
from app.web.routes import router

Base.metadata.create_all(bind=engine)

app = FastAPI(title="SEO Agent", docs_url=None, redoc_url=None)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "web" / "templates"))
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "web" / "static")),
          name="static")
app.include_router(router)
