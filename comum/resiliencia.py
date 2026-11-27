"""
Resiliencia nas chamadas entre servicos.

- CircuitBreaker: veio do C2.A2. Depois de N falhas seguidas abre e recusa na
  hora, depois de um tempo deixa passar uma chamada de teste (meio aberto).
- retentar: tenta de novo com espera progressiva (0.5s, 1s, 2s...) e um pouco
  de aleatoriedade (jitter) pra varios clientes nao tentarem todos juntos.

O tempo-limite fica no proprio requests (timeout=...) em quem chama.
"""
import logging
import random
import threading
import time

log = logging.getLogger("resiliencia")


class CircuitoAberto(Exception):
    """O disjuntor esta aberto e recusou a chamada sem tentar."""


class ErroServico(Exception):
    """O outro servico respondeu, mas com erro 5xx."""


class CircuitBreaker:

    def __init__(self, nome, limite_falhas=5, espera_segundos=30):
        self.nome = nome
        self.limite_falhas = limite_falhas
        self.espera_segundos = espera_segundos
        self.falhas = 0
        self.estado = "fechado"
        self.aberto_em = 0.0
        self._trava = threading.Lock()

    def chamar(self, funcao, *args, **kwargs):
        with self._trava:
            if self.estado == "aberto":
                if time.time() - self.aberto_em >= self.espera_segundos:
                    self._mudar("meio")
                else:
                    raise CircuitoAberto(f"disjuntor '{self.nome}' aberto")
        try:
            resultado = funcao(*args, **kwargs)
        except Exception:
            self._registrar_falha()
            raise
        self._registrar_sucesso()
        return resultado

    def segundos_para_tentar(self):
        if self.estado != "aberto":
            return 0
        return max(0, int(self.espera_segundos - (time.time() - self.aberto_em)) + 1)

    def _mudar(self, novo):
        if novo != self.estado:
            log.warning("disjuntor %s: %s -> %s", self.nome, self.estado, novo)
            self.estado = novo

    def _registrar_falha(self):
        with self._trava:
            self.falhas += 1
            if self.falhas >= self.limite_falhas or self.estado == "meio":
                self._mudar("aberto")
                self.aberto_em = time.time()

    def _registrar_sucesso(self):
        with self._trava:
            self.falhas = 0
            self._mudar("fechado")


def retentar(funcao, tentativas=3, espera_base=0.5, espera_max=8.0, nome=""):
    """Chama funcao() ate dar certo ou acabar as tentativas.

    CircuitoAberto nao e retentado: se o disjuntor abriu nao adianta insistir.
    """
    for tentativa in range(1, tentativas + 1):
        try:
            return funcao()
        except CircuitoAberto:
            raise
        except Exception as e:
            if tentativa == tentativas:
                raise
            espera = min(espera_max, espera_base * 2 ** (tentativa - 1))
            espera = random.uniform(espera / 2, espera)
            log.warning("%s falhou (tentativa %d/%d): %s, nova tentativa em %.2fs",
                        nome, tentativa, tentativas, e, espera)
            time.sleep(espera)
