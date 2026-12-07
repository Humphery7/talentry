from __future__ import annotations

from copy import deepcopy
from typing import Any


def assessment_payload() -> dict[str, Any]:
    return {
        "title": "Backend Engineer Interview Prep",
        "role_family": "software-engineering",
        "summary": "A balanced prep set for a backend role.",
        "question_count": 6,
        "loop_rationale": "A compact six-question loop for a backend role.",
        "estimated_minutes": 45,
        "sections": [
            {
                "id": "s1",
                "type": "behavioural",
                "title": "Behavioural",
                "priority": "high",
                "description": "How you work with others.",
                "estimated_minutes": 15,
                "items": [
                    {
                        "id": "s1-q1",
                        "type": "text_response",
                        "question": "Tell me about a time you disagreed with a teammate.",
                        "topic": "conflict",
                        "difficulty": "medium",
                        "relevance": "high",
                        "estimated_minutes": 5,
                        "evaluation": {
                            "method": "llm_rubric",
                            "rubric": [
                                {
                                    "criterion": "Clarity",
                                    "weight": 2,
                                    "description": "Explains the situation and their role.",
                                },
                                {
                                    "criterion": "Outcome",
                                    "weight": 1,
                                    "description": "Ends with a concrete result.",
                                },
                            ],
                        },
                    },
                    {
                        "id": "s1-q2",
                        "type": "text_response",
                        "question": "Describe a project you owned end to end.",
                        "topic": "ownership",
                        "difficulty": "medium",
                        "relevance": "high",
                        "estimated_minutes": 5,
                        "evaluation": {
                            "method": "llm_rubric",
                            "rubric": [
                                {
                                    "criterion": "Scope",
                                    "weight": 1,
                                    "description": "Explains what they owned.",
                                },
                                {
                                    "criterion": "Impact",
                                    "weight": 2,
                                    "description": "Shows a measurable result.",
                                },
                            ],
                        },
                    },
                ],
            },
            {
                "id": "s2",
                "type": "technical",
                "title": "Technical",
                "priority": "high",
                "description": "Core concepts.",
                "estimated_minutes": 15,
                "items": [
                    {
                        "id": "s2-q1",
                        "type": "multiple_choice",
                        "question": "Which SQL clause filters groups?",
                        "topic": "sql",
                        "difficulty": "easy",
                        "relevance": "high",
                        "estimated_minutes": 3,
                        "options": [
                            {"id": "a", "text": "HAVING"},
                            {"id": "b", "text": "WHERE"},
                            {"id": "c", "text": "ORDER BY"},
                        ],
                        "evaluation": {
                            "method": "objective",
                            "correct_option_id": "a",
                            "explanation": "HAVING filters after aggregation.",
                        },
                    },
                    {
                        "id": "s2-q2",
                        "type": "multiple_choice",
                        "question": "Which index speeds up an equality filter?",
                        "topic": "databases",
                        "difficulty": "medium",
                        "relevance": "high",
                        "estimated_minutes": 3,
                        "options": [
                            {"id": "a", "text": "B-tree"},
                            {"id": "b", "text": "GIN"},
                            {"id": "c", "text": "BRIN"},
                        ],
                        "evaluation": {
                            "method": "objective",
                            "correct_option_id": "a",
                            "explanation": "A B-tree index handles equality and range lookups.",
                        },
                    },
                ],
            },
            {
                "id": "s3",
                "type": "coding",
                "title": "Coding",
                "priority": "medium",
                "description": "Practice problems.",
                "estimated_minutes": 15,
                "items": [
                    {
                        "id": "s3-q1",
                        "type": "external_practice",
                        "question": "Solve Two Sum.",
                        "topic": "arrays",
                        "difficulty": "easy",
                        "relevance": "high",
                        "estimated_minutes": 15,
                        "resource": {
                            "provider": "leetcode",
                            "title": "Two Sum",
                            "url": "https://leetcode.com/problems/two-sum/",
                        },
                        "evaluation": {"method": "activity"},
                    },
                    {
                        "id": "s3-q2",
                        "type": "external_practice",
                        "question": "Solve Valid Parentheses.",
                        "topic": "stacks",
                        "difficulty": "easy",
                        "relevance": "medium",
                        "estimated_minutes": 15,
                        "resource": {
                            "provider": "leetcode",
                            "title": "Valid Parentheses",
                            "url": "https://leetcode.com/problems/valid-parentheses/",
                        },
                        "evaluation": {"method": "activity"},
                    },
                ],
            },
        ],
    }


def fixed_payload() -> dict[str, Any]:
    return deepcopy(assessment_payload())
