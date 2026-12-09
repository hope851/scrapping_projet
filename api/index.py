from fastapi import FastAPI


app = FastAPI(
    title="Scrapping Projet API",
    description="API de statut du projet de scraping.",
    version="1.0.0",
)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": "Scrapping Projet API",
        "status": "ok",
        "docs": "/api/docs",
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
