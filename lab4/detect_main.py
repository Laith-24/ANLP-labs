"""Detector process entry point with environment-configured demo corpus."""
import asyncio
import os
from pathlib import Path

from .detector import watch

if __name__ == "__main__":
    asyncio.run(watch(Path.cwd(), os.getenv("LAB4_CORPUS_ID", "lab4_demo")))
