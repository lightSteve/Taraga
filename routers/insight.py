from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from models import User
from services.stock_service import StockService
from logic.correlation_engine import CorrelationEngine

router = APIRouter()


@router.get("/personal-matches")
def get_personal_matches(user_uuid: str, db: Session = Depends(get_db)):
    """
    Get personalized stock matches using Real Data Logic (StockService)
    """
    service = StockService(db)
    return service.get_analyzed_watchlist(user_uuid)


@router.get("/value-chain")
def get_value_chain(theme_id: int, db: Session = Depends(get_db)):
    """
    Get the hierarchical Value Chain visualization data for a specific theme.
    """
    engine = CorrelationEngine(db)
    tree = engine.get_value_chain_tree(theme_id)

    if not tree:
        raise HTTPException(status_code=404, detail="Theme or Value Chain not found")

    return tree


@router.get("/news-bridge")
def get_news_bridge(db: Session = Depends(get_db)):
    """
    Get the list of 'Bridge News' connecting US events to KR impacts.
    """
    try:
        # 1. Check if Premium Services are enabled
        from services.service_factory import ServiceFactory

        # If premium, try to use Real Data + AI Translation
        if ServiceFactory.use_premium_apis():
            try:
                # A. Fetch Real US News
                news_service = ServiceFactory.get_news_service()
                if hasattr(news_service, "get_business_headlines"):
                    us_news = news_service.get_business_headlines()

                    # B. Translate & Analyze with AI
                    ai_service = ServiceFactory.get_ai_service()
                    if hasattr(ai_service, "translate_bridge_news"):
                        translated_result = ai_service.translate_bridge_news(
                            us_news[:5]
                        )  # Process top 5
                        return translated_result
            except Exception as e:
                print(f"AI Translation failed, returning no news: {e}")

        # 실제 뉴스가 없으면 빈 목록을 돌려준다.
        return {"news": []}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
