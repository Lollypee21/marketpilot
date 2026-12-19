# MarketPilot 🧭
Voice-first sales, inventory and debtor tracking for market traders. Built with Python, Streamlit and AssemblyAI.

## Run
    pip install -r requirements.txt
    export ASSEMBLYAI_API_KEY=your_key     # or paste it in the sidebar
    streamlit run app.py

## How it works
- **Record sale**: record a voice note ("sold 3 rice to Ade on credit"), AssemblyAI transcribes it, the app pre-fills the sale, you confirm.
- **Inventory**: products, prices, stock; selling auto-deducts stock.
- **Low stock**: dashboard banner when stock <= each product's alert level.
- **Debtors**: unpaid/part-paid sales add to a customer's balance; record repayments to clear it.
