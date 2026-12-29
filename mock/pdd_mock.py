"""保留原来的 python -m mock.pdd_mock 用法。"""
from pdd_cs.demo.mock import DEFAULT_CS, MockPDDServer, MockState, main, make_push

__all__ = ["DEFAULT_CS", "MockPDDServer", "MockState", "main", "make_push"]

if __name__ == "__main__":
    raise SystemExit(main())
