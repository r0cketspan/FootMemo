# -*- coding: utf-8 -*-
"""Memory 서버와 API 계약 패키지.

이 패키지 초기화에서 torch/transformers 를 import 하지 않는다 — 메인 API 가 schemas 를
import 하므로 규칙 1 전이 검사 대상이다(02 spec 3.7).
"""
