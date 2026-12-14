import os
import subprocess
import sys

from karaoke.browsers import (Browser, ProcInfo, find_browsers, list_processes, process_alive,
                              process_created)

P = ProcInfo


def test_find_browsers_picks_roots_only():
    procs = [P(100, 4, "chrome.exe"), P(101, 100, "chrome.exe"), P(102, 100, "chrome.exe"),
             P(200, 4, "msedge.exe"), P(201, 200, "msedge.exe"), P(300, 50, "msedgewebview2.exe"),
             P(400, 4, "notepad.exe")]
    assert find_browsers(procs) == [Browser("chrome.exe", "크롬", 100), Browser("msedge.exe", "엣지", 200)]


def test_find_browsers_numbers_extra_roots_and_ignores_case():
    procs = [P(10, 1, "Chrome.exe"), P(20, 1, "chrome.exe")]
    assert [(b.label, b.pid) for b in find_browsers(procs)] == [("크롬", 10), ("크롬 2", 20)]


def test_find_browsers_ignores_stale_parent_with_reused_pid():
    # 브라우저가 업데이트로 스스로 다시 켜지면 새 최상위의 부모는 이미 꺼진 옛 최상위다.
    # 그 번호를 같은 이름의 자식이 다시 받아도, 나중에 생긴 프로세스는 부모가 될 수 없다.
    procs = [P(5000, 700, "chrome.exe", created=100), P(700, 5000, "chrome.exe", created=200),
             P(5001, 5000, "chrome.exe", created=300)]
    assert [b.pid for b in find_browsers(procs)] == [5000]


def test_process_created_time():
    assert process_created(os.getpid()) > 0
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    del p
    assert process_created(2 ** 31 - 4) == 0


def test_find_browsers_empty():
    assert find_browsers([P(1, 0, "System")]) == []


def test_list_processes_contains_this_python():
    me = [p for p in list_processes() if p.pid == os.getpid()]
    assert me and me[0].name.lower().startswith("python")


def test_process_alive():
    assert process_alive(os.getpid()) is True
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert process_alive(p.pid) is False
