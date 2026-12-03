from . import codalab, datafountain, drivendata, evalai, kaggle, tianchi, xfyun, zindi
from .common import SourceSkipped

SOURCES = {m.NAME: m for m in (kaggle, tianchi, datafountain, xfyun, zindi, evalai, drivendata, codalab)}
LABELS = {name: m.LABEL for name, m in SOURCES.items()}

__all__ = ["SOURCES", "LABELS", "SourceSkipped"]
