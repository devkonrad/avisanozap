# WhatsApp do cliente no painel (#52 / #53)

## Decisão
Lembretes/confirmações do negócio saem do WhatsApp da própria empresa
(barbearia/salão), conectado no painel. Não dependemos de um número
central nosso para mensagens do tenant.

## Curto prazo: Evolution QR por tenant
- `WhatsAppConnection` 1:1 com `ProfessionalProfile`: provider, status
  (DISCONNECTED/CONNECTING/CONNECTED/ERROR), `instance_name` única
  derivada do UUID do perfil, telefone, erro, última checagem e campos
  Cloud futuros.
- Painel `dashboard/whatsapp/`: conectar (QR transitório, nunca salvo
  em banco/log), polling de status, desconectar (logout Evolution).
- Envio do tenant (`professional=` em `send_whatsapp_message`) exige
  conexão CONNECTED; sem conexão falha com `whatsapp_not_connected`
  gravado em `WhatsAppReminder.failure_reason`. Fallback para número
  central só com `WHATSAPP_ALLOW_CENTRAL_FALLBACK=1` (transição).
- Mensagens de plataforma (cadastro, prospecção) seguem no número central.
- Webhook Evolution roteia por `instance`: SIM/NÃO só afeta o tenant
  dono da instância; instância desconhecida é ignorada; `fromMe` ignorado.
- Risco assumido e comunicado na UI: QR/Baileys é canal não oficial,
  sujeito a instabilidade/banimento; celular precisa de internet.

## Longo prazo: Cloud API Embedded Signup (#53)
Cliente conecta a própria WABA/número via Embedded Signup oficial;
reaproveita `WhatsAppConnection` (`provider=cloud_embedded`,
`cloud_waba_id`, `cloud_phone_number_id`) e a abstração em
`appointments/whatsapp.py`. Exige app Meta Tech Provider, verificação,
pagamento, templates por tenant e janela de 24h.

## Operação
- Evolution precisa aceitar múltiplas instâncias e webhook global
  apontando para `api/webhooks/evolution/` com token, incluindo
  eventos `messages.upsert` de todas as instâncias.
- Validar em produção após merge/deploy: conectar número de teste,
  receber lembrete dele, responder SIM/NÃO, desconectar e conferir
  falha clara sem fallback.
