from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from routers import briefing, themes, market, insight, watchlist, calendar, system

app = FastAPI(
    title="Taraga API",
    description="Wall Street to Yeouido - US to Korean Market Analysis",
    version="1.0.0",
)

# CORS middleware for frontend communication
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(briefing.router, prefix="/api/v1/briefing", tags=["Briefing"])
app.include_router(themes.router, prefix="/api/v1/themes", tags=["Themes"])
app.include_router(market.router, prefix="/api/v1/market", tags=["Market"])
app.include_router(insight.router, prefix="/api/v1/insight", tags=["Insight"])
app.include_router(watchlist.router, prefix="/api/v1/watchlist", tags=["Watchlist"])
app.include_router(calendar.router, prefix="/api/v1/calendar", tags=["Calendar"])
app.include_router(system.router, prefix="/api/v1/system", tags=["System"])


@app.get("/")
def root():
    """Root endpoint"""
    return {
        "message": "🌉 Welcome to Taraga API - Wall Street to Yeouido Bridge",
        "version": "1.0.0",
        "docs": "/docs",
    }


@app.get("/health")
def health_check():
    """Health check endpoint"""
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    # 로그인 없는 API이므로 이 컴퓨터에서만 접속하게 한다.
    uvicorn.run(app, host="127.0.0.1", port=8000)
