# Forja Nobre 3D — Precificação

Calculadora desktop em Python para estimar custos de peças impressas em 3D, com a identidade visual da Forja Nobre 3D. A interface mostra o custo total do lote, o custo por peça e a composição dos custos.

## Executar

Requer Python 3 com Tkinter disponível. No Windows, execute na pasta do projeto:

```powershell
python calculadora_precificacao.py
```

## Como o cálculo funciona

- **Filamento:** valor por kg × gramas utilizados ÷ 1.000.
- **Energia:** gasto por hora × tempo total de impressão.
- **Subtotal:** filamento + energia + gastos adicionais do lote.
- **Taxa adicional:** percentual aplicado ao subtotal.
- **Total por peça:** custo total do lote ÷ quantidade de peças.

O tempo e os gastos adicionais são informados para o lote inteiro.

## Testes

```powershell
python -m unittest
```
