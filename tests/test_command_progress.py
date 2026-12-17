"""run_steps_with_progress no es penja quan un pas escriu molt a stderr
(abans es llegia només al final i, passat el buffer de la canonada, el
fill quedava bloquejat escrivint)."""

import sys
import threading

from src.ui.command_progress import run_steps_with_progress


class _Bar:
    def progress(self, *args, **kwargs):
        pass


class _Box:
    def progress(self, *args, **kwargs):
        return _Bar()


def test_a_step_with_a_lot_of_stderr_does_not_hang():
    code = (
        "import sys\n"
        "sys.stderr.write('x' * 200_000)\n"
        "sys.stderr.flush()\n"
        "print('fet')\n"
    )
    result = {}
    worker = threading.Thread(
        target=lambda: result.update(r=run_steps_with_progress(
            [[sys.executable, "-c", code]], "Prova", container=_Box(),
        )),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "s'ha penjat"
    rc, out, err = result["r"]
    assert rc == 0 and "fet" in out and len(err) == 200_000
