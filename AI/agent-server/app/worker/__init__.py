"""Kafka AI 워커 — `python -m app.worker`.

Java 가 `ai.chat.request` 에 넣은 요청을 소비하고 `ai.chat.events` 로 진행·결과를 낸다.
계약은 `python_ai_worker_spec_v0.1` + Java 파서 실제 코드 (events.py 참조).
"""
