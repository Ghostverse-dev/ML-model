import asyncio
import logging
import os
import sys

# Add project root to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from api.gist.service import enhance_gist_internal
from core.config import settings

logging.basicConfig(level=logging.INFO)

async def test_gist_enhancement():
    test_text = "Shashi and Lohith are best friends since college in Kerala. They once went on a road trip to Wayanad. They struggled to find food because it was Eid and everything was closed. They eventually found a small shop and ate Maggi. It was a funny moment. Now they are closer than ever."
    
    print("\n--- Testing Gist Enhancement ---")
    print(f"Input Text: {test_text}")
    print("--------------------------------\n")
    
    try:
        enhanced, recommendations, suggested_count = await enhance_gist_internal(test_text, user_id="test_user_123")
        print("Enhanced Gist:")
        print(enhanced)
        print("\n--------------------------------")
        print(f"Output Word Count: {len(enhanced.split())}")
    except Exception as e:
        print(f"Error during enhancement: {e}")

if __name__ == "__main__":
    asyncio.run(test_gist_enhancement())
