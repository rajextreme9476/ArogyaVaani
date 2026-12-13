"""PyCharm entry point: right-click → Run 'run'. Serves on http://0.0.0.0:8080 (doctor console at /doctor)."""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, reload=True)
