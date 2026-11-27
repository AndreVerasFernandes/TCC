"""
Calibração da balança (HX711) + tara do prato — gera o calibracao_hx711.json.

Passos (siga as mensagens na tela):
  1. Balança VAZIA                → offset (zero)
  2. Peso CONHECIDO (ex.: 500 g)  → fator de escala
  3. PRATO VAZIO padrão           → tara do prato (descontada em toda captura)

Rode no Raspberry, na mesma pasta do fluxoComEnvioPI.py:
    python3 calibrar_hx711.py            # calibração completa
    python3 calibrar_hx711.py --tara     # só refaz a tara (troca de modelo de prato)
"""

import json
import sys
import time

import lgpio

DT = 5
SCK = 6
ARQUIVO_CALIBRACAO = "calibracao_hx711.json"
AMOSTRAS = 30

chip = lgpio.gpiochip_open(0)
lgpio.gpio_claim_input(chip, DT)
lgpio.gpio_claim_output(chip, SCK, 0)


def ler_hx711():
    while lgpio.gpio_read(chip, DT) == 1:
        time.sleep(0.001)
    valor = 0
    for _ in range(24):
        lgpio.gpio_write(chip, SCK, 1)
        valor = (valor << 1) | lgpio.gpio_read(chip, DT)
        lgpio.gpio_write(chip, SCK, 0)
    lgpio.gpio_write(chip, SCK, 1)
    lgpio.gpio_write(chip, SCK, 0)
    if valor & 0x800000:
        valor -= 0x1000000
    return valor


def media_bruta(amostras=AMOSTRAS):
    """Média das leituras, descartando as 2 primeiras e os 10% extremos (ruído)."""
    for _ in range(2):
        ler_hx711()
    leituras = sorted(ler_hx711() for _ in range(amostras))
    corte = max(1, amostras // 10)
    uteis = leituras[corte:-corte]
    return sum(uteis) / len(uteis)


def esperar(mensagem):
    input(f"\n{mensagem}\nPressione ENTER quando estiver pronto...")


def carregar():
    try:
        with open(ARQUIVO_CALIBRACAO, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def salvar(dados):
    with open(ARQUIVO_CALIBRACAO, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2)
    print(f"\nSalvo em {ARQUIVO_CALIBRACAO}: {dados}")


def medir_tara(dados):
    esperar("Coloque o PRATO VAZIO (modelo usado no hospital), sem bandeja, sobre a balança.")
    tara = (media_bruta() - dados["offset"]) / dados["fator_escala"]
    print(f"Tara do prato: {tara:.1f} g")
    return round(tara, 1)


try:
    dados = carregar()
    if "--tara" in sys.argv:
        if "offset" not in dados:
            print("Faça a calibração completa primeiro: python3 calibrar_hx711.py")
            sys.exit(1)
    else:
        esperar("1/3 — Deixe a balança VAZIA.")
        dados["offset"] = media_bruta()
        print(f"Offset: {dados['offset']:.2f}")

        peso_ref = float(input("\n2/3 — Qual o peso conhecido que vai usar, em gramas? (ex.: 500): ").replace(",", "."))
        esperar(f"Coloque o peso de {peso_ref:g} g sobre a balança.")
        dados["fator_escala"] = (media_bruta() - dados["offset"]) / peso_ref
        print(f"Fator de escala: {dados['fator_escala']:.4f}")

        esperar(f"Confira: retire e coloque de novo o peso de {peso_ref:g} g.")
        conferido = (media_bruta() - dados["offset"]) / dados["fator_escala"]
        print(f"Leitura: {conferido:.1f} g (erro {conferido - peso_ref:+.1f} g)")
        print("\n3/3 — Tara do prato")

    dados["tara_prato_g"] = medir_tara(dados)
    salvar(dados)

finally:
    lgpio.gpio_write(chip, SCK, 0)
    lgpio.gpiochip_close(chip)
