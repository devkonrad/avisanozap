# Cupons de marketing

Cupons são criados no Django Admin em **Billing > Cupons** e servem para
ações em datas específicas, parcerias e recuperação de clientes.

## Tipos

- **Dias gratuitos** (`FREE_DAYS`): usado na criação da conta. Soma os dias
  ao trial padrão. Ex.: trial de 15 dias + cupom de 15 dias = 30 dias de
  degustação. Funciona mesmo com o trial padrão desabilitado.
- **Desconto percentual** (`DISCOUNT_PERCENT`): usado no checkout.
  Ex.: `NATAL30` com 30% sobre R$ 19,90 cobra R$ 13,93 no Pix.
- **Desconto em valor** (`DISCOUNT_AMOUNT`): usado no checkout.
  Ex.: `MENOS5` com R$ 5,00 sobre R$ 19,90 cobra R$ 14,90 no Pix.

## Regras

- Código único, sem diferenciar maiúsculas de minúsculas.
- Validade opcional com início e fim (`starts_at` / `expires_at`).
- Limite total de usos opcional (`max_redemptions`); vazio = ilimitado.
- Um uso por conta: a identidade é o perfil profissional ou o e-mail do
  checkout, então quem pagou como visitante não reutiliza o cupom depois de
  criar a conta com o mesmo e-mail.
- Sem acumular: uma compra aceita um único cupom. Depois que o checkout do
  provedor é criado, o valor não pode mais ser alterado por cupom.
- Desconto nunca zera a cobrança: o mínimo cobrado é R$ 0,01, porque o
  checkout Pix do provedor não aceita valor zero.
- Cupom de dias gratuitos não vale no checkout e cupom de desconto não vale
  no cadastro; a tela orienta onde usar cada um.
- Usos ficam registrados em **Billing > Usos de cupom**, com desconto ou dias
  concedidos, para medir cada campanha.

## Links de campanha

O código pode ir pré-preenchido na URL com `?cupom=CODIGO`:

- Cadastro: `/accounts/signup/?cupom=DIAS15`
- Checkout: `/billing/checkout/<codigo-do-plano>/?cupom=NATAL30`

## Criar uma ação

1. No Admin, crie o cupom com código, tipo, valor, validade e limite.
2. Divulgue o código ou o link com `?cupom=`.
3. Acompanhe os usos em **Usos de cupom**.
4. Para encerrar antes do prazo, desmarque **Ativo**.
