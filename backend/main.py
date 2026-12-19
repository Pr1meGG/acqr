from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers.review import router

app = FastAPI(title="acqr backend")

# Wide-open CORS: the frontend is served from a different origin (Vercel)
# and there is no auth or cookie use. Tighten this before adding either.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/")
def health():
    return {"status": "ok", "service": "acqr-backend"}
