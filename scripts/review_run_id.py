#!/usr/bin/env python3
"""Allocate an identifier for one review or rereview execution."""

from uuid import uuid4


def new_review_run_id() -> str:
    """Use OS randomness so concurrent and disconnected reviewers need no counter."""
    return f"CCR-{uuid4().hex}"


if __name__ == "__main__":
    print(new_review_run_id())
