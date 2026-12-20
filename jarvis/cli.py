"""Русскоязычный консольный интерфейс JARVIS v0.1."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable

from . import __app_name__, __version__
from .confirmations import ConsoleConfirmation
from .config import AppConfig
from .core.agent import TaskReport
from .core.task import TaskState
from .planning.plan import Plan
from .runtime import Application, build_application

BANNER_WIDTH = 41
GREETING = "Здравствуйте, {name}. Я готов к работе."

HELP_TEXT = """Доступные команды:
  /help        — этот список
  /tools       — доступные инструменты
  /status      — состояние приложения
  /permissions — политика разрешений
  /clear       — очистка истории диалога
  /exit        — выход

Примеры поручений:
  «Который час?»
  «Проверь характеристики компьютера, свободное место на дисках и сохрани отчёт.»
  «Открой калькулятор»
  «Создай папку отчёты»
  «Отмени выключение компьютера»

Подсказка: Ctrl+C прерывает текущую задачу, не закрывая программу."""


@dataclass
class ConsoleIO:
    read: Callable[[str], str]
    write: Callable[[str], None]

    def ask(self, prompt: str) -> str:
        return self.read(prompt)

    def say(self, text: str = "") -> None:
        self.write(text)


class JarvisCLI:
    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        io: ConsoleIO | None = None,
        model=None,
        bridge=None,
        check_health: bool = True,
    ) -> None:
        self.config = config or AppConfig.load()
        if io is None:
            io = ConsoleIO(read=lambda prompt: input(prompt), write=lambda text: print(text, flush=True))
        self.io = io
        self.check_health = check_health
        self.confirmations = ConsoleConfirmation(write=self.io.say, ask=self.io.ask)
        self.app = build_application(
            self.config,
            model=model,
            bridge=bridge,
            confirmations=self.confirmations,
            on_plan=self._on_plan,
            on_step=self._on_step,
        )
        self._running = True

    # ==================================================================
    # Запуск
    # ==================================================================
    def run(self) -> int:
        self._print_banner()
        self.io.say("")
        self.io.say("Джарвис: " + GREETING.format(name=self.config.ui.user_name))
        self.io.say("Введите /help для списка команд.")
        self.io.say("")

        while self._running:
            try:
                raw = self.io.ask("Вы: ")
            except EOFError:
                self.io.say("")
                self.io.say("Завершение работы. До встречи.")
                return 0
            except KeyboardInterrupt:
                self.io.say("")
                self.io.say("Диалог не прерван. Для выхода введите /exit.")
                continue

            text = (raw or "").strip()
            if not text:
                continue

            if text.startswith("/"):
                if self._handle_command(text):
                    return 0
                continue

            try:
                report = self.app.agent.handle(text)
            except KeyboardInterrupt:
                self.app.agent.tasks.cancel_current("Ctrl+C")
                self.io.say("")
                self.io.say("Джарвис: выполнение прервано.")
                self.io.say("")
                continue

            self._print_report(report)
            self.io.say("")
        return 0

    # ==================================================================
    # Отображение
    # ==================================================================
    def _print_banner(self) -> None:
        line = "=" * BANNER_WIDTH
        self.io.say(line)
        self.io.say(f"{__app_name__} v{__version__}".center(BANNER_WIDTH))
        self.io.say(line)
        self.io.say("")

        status = self.app.status() if self.check_health else None
        if status is None:
            state = "проверка отключена"
        elif status.available and not status.detail:
            state = "подключена"
        elif status.available:
            state = f"подключена ({status.detail})"
        else:
            state = "недоступна"

        self.io.say(f"Локальная нейросеть: {state}")
        self.io.say(f"Модель: {self.config.model.model}")
        self.io.say(f"Доступные инструменты: {len(self.app.registry)}")
        if status is not None and not status.available:
            self.io.say("Статус: ограниченный режим (простые команды работают)")
        else:
            self.io.say("Статус: готов к работе")

    def _on_plan(self, plan: Plan) -> None:
        total = len(plan.steps)
        self.io.say("")
        self.io.say(f"Джарвис: Составляю план: {plan.goal}")
        self.io.say("")
        for index, step in enumerate(plan.steps, start=1):
            tool = self.app.registry.get(step.tool)
            label = tool.label(step.arguments) if tool is not None else step.tool
            self.io.say(f"[{index}/{total}] {label}")
        self.io.say("")

    def _on_step(self, report) -> None:
        mark = "✓" if report.ok else "✗"
        self.io.say(f"    {mark} {report.message}")

    def _print_report(self, report: TaskReport) -> None:
        prefix = "Джарвис: "
        if report.state is TaskState.AWAITING_INPUT and report.question:
            self.io.say(prefix + report.question)
            return
        summary = report.summary or "Готово."
        lines = summary.splitlines() or [summary]
        self.io.say(prefix + lines[0])
        for line in lines[1:]:
            self.io.say(line)

    # ==================================================================
    # Команды
    # ==================================================================
    def _handle_command(self, text: str) -> bool:
        name = text.split()[0].lower()
        if name in {"/exit", "/quit", "/выход"}:
            self.io.say("Завершение работы. До встречи.")
            self._running = False
            return True
        if name == "/help":
            self.io.say(HELP_TEXT)
            return False
        if name == "/tools":
            self._print_tools()
            return False
        if name == "/status":
            self._print_status()
            return False
        if name == "/permissions":
            self._print_permissions()
            return False
        if name == "/clear":
            cleared = self.app.memory.clear()
            self.io.say(f"История диалога очищена (сообщений удалено: {cleared}).")
            return False
        if name == "/cancel":
            if self.app.agent.tasks.cancel_current("отменено командой /cancel"):
                self.io.say("Задача помечена как отменённая.")
            else:
                self.io.say("Активной задачи нет.")
            return False
        self.io.say(f"Неизвестная команда: {name}. Введите /help.")
        return False

    def _print_tools(self) -> None:
        self.io.say(f"Доступные инструменты ({len(self.app.registry)}):")
        for category, names in self.app.registry.names_by_category().items():
            self.io.say(f"  [{category}]")
            for name in names:
                tool = self.app.registry.require(name)
                self.io.say(f"    {name} — {tool.description}")
        self.io.say("")

    def _print_status(self) -> None:
        status = self.app.status()
        snapshot = self.app.memory.snapshot()
        task = self.app.agent.tasks.current
        self.io.say("Состояние JARVIS:")
        self.io.say(f"  Python: {sys.version.split()[0]}")
        self.io.say(f"  Модель: {self.config.model.model} ({self.config.model.base_url})")
        if status.available:
            detail = f" ({status.detail})" if status.detail else ""
            self.io.say(f"  Ollama: доступна{detail}")
        else:
            self.io.say(f"  Ollama: недоступна — {status.detail}")
        self.io.say(f"  Инструментов: {len(self.app.registry)}")
        self.io.say(f"  Рабочая папка: {self.config.workspace}")
        self.io.say(f"  История диалога: {snapshot.messages} сообщ., ~{snapshot.tokens} токенов")
        self.io.say(f"  Журнал действий: {self.config.log_file}")
        self.io.say(f"  Лимиты: {self.config.agent.max_steps} действий, "
                    f"{self.config.agent.max_step_retries} повтора, таймаут {self.config.agent.operation_timeout:g} с")
        if task is not None:
            self.io.say(f"  Последняя задача: {task.id} — {task.state.value}")
        self.io.say(f"  Подтверждений в очереди: {self.app.permissions.pending_grants}")

    def _print_permissions(self) -> None:
        self.io.say("Политика разрешений (permissions.json):")
        for row in self.app.permissions.snapshot():
            level = {"allow": "РАЗРЕШЕНО", "confirm": "ПОДТВЕРЖДЕНИЕ", "deny": "ЗАПРЕЩЕНО"}[row["level"]]
            suffix = " [отдельное подтверждение]" if row.get("explicit_ack") else ""
            self.io.say(f"  {row['tool']:<20} {level}{suffix}")
        self.io.say("")


def run_cli(config: AppConfig | None = None) -> int:
    return JarvisCLI(config).run()


def print_diagnostics(config: AppConfig | None = None) -> int:
    """Быстрая проверка окружения (``python main.py --check``)."""

    config = config or AppConfig.load()
    app = build_application(config, confirmations=ConsoleConfirmation(
        write=lambda text: print(text), ask=lambda prompt: ""
    ))
    status = app.status()
    print("JARVIS v" + __version__)
    print(f"  Python: {sys.version.split()[0]}")
    print(f"  Проект: {config.root}")
    print(f"  Workspace: {config.workspace}")
    print(f"  Журнал: {config.log_file}")
    print(f"  Файл разрешений: {config.permissions_file} "
          f"({'найден' if config.permissions_file.is_file() else 'нет — используются встроенные'})")
    print(f"  Инструментов: {len(app.registry)}")
    print(f"  Модель: {config.model.model}")
    print(f"  Ollama {config.model.base_url}: "
          f"{'доступна' if status.available else 'недоступна'}"
          + (f" ({status.detail})" if status.detail else ""))
    if status.models:
        print("  Загруженные модели: " + ", ".join(status.models[:8]))
    return 0 if status.available else 2
