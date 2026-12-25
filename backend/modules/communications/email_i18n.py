"""Localized copy for Lodge-authored transactional email.

User-authored operation and pipeline email is deliberately not translated.
Only Lodge-owned subjects, instructions, digests, invitations, and delivery
tests pass through this module.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.modules.tenants.locales import FALLBACK_LOCALE, SUPPORTED_LOCALES


@dataclass(frozen=True)
class EmailCopy:
    digest_heading: str
    digest_preferences: str
    digest_subject_one: str
    digest_subject_many: str
    fallback_event: str
    project_created: str
    project_renamed: str
    project_deleted: str
    tag_added: str
    tag_removed: str
    membership_change: str
    access_request: str
    asset_share: str
    glossary_term: str
    login_requested: str
    usage_threshold: str
    invoice_drafted: str
    billing_past_due: str
    billing_restricted: str
    billing_restored: str
    billing_canceled: str
    billing_trial_ending: str
    setup_subject: str
    setup_body: str
    delivery_test_subject: str
    resend_test_body: str
    smtp_test_body: str
    personal_test_subject: str
    personal_test_body: str
    verification_subject: str
    verification_body: str
    welcome_subject: str
    welcome_body: str
    welcome_growth_trial: str
    welcome_free_after_trial: str
    reset_subject: str
    reset_body: str
    guest_link_subject: str = "Your sign-in link for {app}"
    guest_link_body: str = (
        "Hi {name},\n\nUse this link to sign in to {app}:\n\n{url}\n\n"
        "The link works once and expires at {expires}. If you did not ask for it, "
        "ignore this email."
    )


_COPY: dict[str, EmailCopy] = {
    "en": EmailCopy(
        verification_subject="Confirm your email for Lodge",
        verification_body=(
            "Confirm your email and choose a password to open your Lodge workspace.\n\n"
            "{url}\n\n"
            "This link expires at {expires}. If you did not request it, ignore "
            "this email."
        ),
        welcome_subject="Your Lodge workspace is ready",
        welcome_body=(
            "Hi {name},\n\n{trial}Your Lodge workspace is ready. Come back to it any time:\n\n"
            "{url}\n\n"
            "Reply to this email if you have a question."
        ),
        welcome_growth_trial="Your 14-day Growth trial is on. No card needed.",
        welcome_free_after_trial=(
            "This email already had a Growth trial, so your organization is on the Free plan. "
            "You can choose a plan any time in Billing."
        ),
        reset_subject="Reset your Lodge password",
        reset_body=(
            "Use this link once to choose a new password.\n\n"
            "{url}\n\n"
            "This link expires at {expires}. If you did not request it, ignore "
            "this email."
        ),
        digest_heading="Here's your Lodge digest:",
        digest_preferences="You can manage your notification preferences in Lodge.",
        digest_subject_one="Lodge: 1 new update",
        digest_subject_many="Lodge: {count} new updates",
        fallback_event="An event on a project you follow.",
        project_created="Project created: {name}",
        project_renamed="Project renamed: {old_name} -> {new_name}",
        project_deleted="Project deleted: {name}",
        tag_added="Tag '{label}' added to {kind}",
        tag_removed="Tag '{label}' removed from {kind}",
        membership_change="Membership change: {verb}",
        access_request="Access request: {verb}",
        asset_share="Asset share: {verb}",
        glossary_term="Glossary term {term}: {verb}",
        login_requested=(
            "{asker} asked you to sign in for {sources}. Open Connections in the project to answer."
        ),
        usage_threshold="{tenant}: {metric} reached {threshold}% of its allowance",
        invoice_drafted="{tenant}: the {period} invoice draft is ready for review",
        billing_past_due=(
            "{tenant}: a payment failed. Update the card in Billing & Usage "
            "within 7 days to keep the organization writable"
        ),
        billing_restricted=(
            "{tenant}: the organization is read-only until billing is resolved in Billing & Usage"
        ),
        billing_restored=("{tenant}: billing is resolved and the organization is writable again"),
        billing_canceled=(
            "{tenant}: the plan ended and the organization is read-only. "
            "Export its data within 30 days, after which it is deleted"
        ),
        billing_trial_ending=(
            "{tenant}: the free trial ends on {date}. The {plan} plan starts "
            "then unless it is canceled in Billing & Usage"
        ),
        setup_subject="Set your {app_name} password",
        setup_body=(
            "Hi {name},\n\nYou have been invited to {app_name}. Set your password to get "
            "started:\n\n{url}\n\nThis link can be used once and expires at {expires}.\n\n"
            "If you were not expecting this invitation, you can ignore this email."
        ),
        delivery_test_subject="Lodge email delivery test",
        resend_test_body=(
            "This is a Lodge email delivery test for {tenant}.\n\nIf you received this "
            "message, this tenant's Resend API key and sender address are configured "
            "correctly and email operations will deliver."
        ),
        smtp_test_body=(
            "This is a Lodge email delivery test for {tenant}.\n\nIf you received this "
            "message, this tenant's SMTP credentials are configured correctly and email "
            "operations will deliver."
        ),
        personal_test_subject="Lodge personal email test",
        personal_test_body="Your personal Lodge email provider is configured correctly.",
    ),
    "es": EmailCopy(
        verification_subject="Confirma tu correo para Lodge",
        verification_body=(
            "Confirma tu correo y elige una contraseña para abrir tu espacio de Lodge.\n\n"
            "{url}\n\n"
            "El enlace vence el {expires}. Si no lo solicitaste, ignora este "
            "correo."
        ),
        welcome_subject="Tu espacio de Lodge está listo",
        welcome_body=(
            "Hola, {name}:\n\n{trial}Tu espacio de Lodge está listo. Vuelve cuando quieras:\n\n"
            "{url}\n\n"
            "Responde a este correo si tienes alguna pregunta."
        ),
        welcome_growth_trial="Tu prueba de Growth de 14 días ya está activa. No necesitas tarjeta.",
        welcome_free_after_trial=(
            "Este correo ya tuvo una prueba de Growth, así que tu organización "
            "está en el plan Free. Puedes elegir un plan cuando quieras en Facturación."
        ),
        reset_subject="Restablece tu contraseña de Lodge",
        reset_body=(
            "Usa este enlace una sola vez para elegir una contraseña nueva.\n\n"
            "{url}\n\n"
            "El enlace vence el {expires}. Si no lo solicitaste, ignora este "
            "correo."
        ),
        digest_heading="Este es tu resumen de Lodge:",
        digest_preferences="Puedes administrar tus preferencias de notificación en Lodge.",
        digest_subject_one="Lodge: 1 actualización nueva",
        digest_subject_many="Lodge: {count} actualizaciones nuevas",
        fallback_event="Un evento en un proyecto que sigues.",
        project_created="Proyecto creado: {name}",
        project_renamed="Proyecto renombrado: {old_name} -> {new_name}",
        project_deleted="Proyecto eliminado: {name}",
        tag_added="Etiqueta '{label}' añadida a {kind}",
        tag_removed="Etiqueta '{label}' eliminada de {kind}",
        membership_change="Cambio de membresía: {verb}",
        access_request="Solicitud de acceso: {verb}",
        asset_share="Recurso compartido: {verb}",
        glossary_term="Término del glosario {term}: {verb}",
        login_requested=(
            "{asker} te pidió que inicies sesión para {sources}. "
            "Abre Conexiones en el proyecto para responder."
        ),
        usage_threshold="{tenant}: {metric} alcanzó el {threshold}% de su asignación",
        invoice_drafted="{tenant}: el borrador de la factura de {period} está listo para revisar",
        billing_past_due=(
            "{tenant}: un pago falló. Actualiza la tarjeta en Facturación y uso "
            "en 7 días para seguir pudiendo editar la organización"
        ),
        billing_restricted=(
            "{tenant}: la organización es de solo lectura hasta resolver la "
            "facturación en Facturación y uso"
        ),
        billing_restored=(
            "{tenant}: la facturación está resuelta y la organización vuelve a admitir cambios"
        ),
        billing_canceled=(
            "{tenant}: el plan terminó y la organización es de solo lectura. "
            "Exporta sus datos en 30 días; después se eliminan"
        ),
        billing_trial_ending=(
            "{tenant}: la prueba gratuita termina el {date}. El plan {plan} "
            "empieza entonces salvo que se cancele en Facturación y uso"
        ),
        setup_subject="Configura tu contraseña de {app_name}",
        setup_body=(
            "Hola {name}:\n\nTe han invitado a {app_name}. Configura tu contraseña para "
            "comenzar:\n\n{url}\n\nEste enlace se puede usar una vez y vence el {expires}.\n\n"
            "Si no esperabas esta invitación, puedes ignorar este correo."
        ),
        delivery_test_subject="Prueba de entrega de correo de Lodge",
        resend_test_body=(
            "Esta es una prueba de entrega de correo de Lodge para {tenant}.\n\n"
            "Si recibiste este mensaje, la clave de API de Resend y la dirección "
            "del remitente están configuradas correctamente."
        ),
        smtp_test_body=(
            "Esta es una prueba de entrega de correo de Lodge para {tenant}.\n\n"
            "Si recibiste este mensaje, las credenciales SMTP están configuradas "
            "correctamente."
        ),
        personal_test_subject="Prueba del correo personal de Lodge",
        personal_test_body=(
            "Tu proveedor de correo personal de Lodge está configurado correctamente."
        ),
    ),
    "fr": EmailCopy(
        verification_subject="Confirmez votre adresse pour Lodge",
        verification_body=(
            "Confirmez votre adresse et choisissez un mot de passe pour ouvrir votre "
            "espace Lodge.\n\n"
            "{url}\n\n"
            "Ce lien expire le {expires}. Si vous ne l’avez pas demandé, ignorez "
            "ce message."
        ),
        welcome_subject="Votre espace Lodge est prêt",
        welcome_body=(
            "Bonjour {name},\n\n{trial}"
            "Votre espace Lodge est prêt. Revenez-y quand vous voulez :\n\n"
            "{url}\n\n"
            "Répondez à ce message si vous avez une question."
        ),
        welcome_growth_trial="Votre essai Growth de 14 jours est activé. Aucune carte nécessaire.",
        welcome_free_after_trial=(
            "Cette adresse a déjà eu un essai Growth, votre organisation est "
            "donc sur le forfait Free. Vous pouvez choisir un forfait à tout "
            "moment dans Facturation."
        ),
        reset_subject="Réinitialisez votre mot de passe Lodge",
        reset_body=(
            "Utilisez ce lien une seule fois pour choisir un nouveau mot de passe.\n\n"
            "{url}\n\n"
            "Ce lien expire le {expires}. Si vous ne l’avez pas demandé, ignorez "
            "ce message."
        ),
        digest_heading="Voici votre récapitulatif Lodge :",
        digest_preferences="Vous pouvez gérer vos préférences de notification dans Lodge.",
        digest_subject_one="Lodge : 1 nouvelle mise à jour",
        digest_subject_many="Lodge : {count} nouvelles mises à jour",
        fallback_event="Un événement dans un projet que vous suivez.",
        project_created="Projet créé : {name}",
        project_renamed="Projet renommé : {old_name} -> {new_name}",
        project_deleted="Projet supprimé : {name}",
        tag_added="Étiquette « {label} » ajoutée à {kind}",
        tag_removed="Étiquette « {label} » retirée de {kind}",
        membership_change="Modification d’adhésion : {verb}",
        access_request="Demande d’accès : {verb}",
        asset_share="Partage de ressource : {verb}",
        glossary_term="Terme du glossaire {term} : {verb}",
        login_requested=(
            "{asker} vous demande de vous connecter pour {sources}. "
            "Ouvrez Connexions dans le projet pour répondre."
        ),
        usage_threshold="{tenant} : {metric} a atteint {threshold} % de son allocation",
        invoice_drafted="{tenant} : le brouillon de facture de {period} est prêt à être vérifié",
        billing_past_due=(
            "{tenant} : un paiement a échoué. Mettez à jour la carte dans "
            "Facturation et utilisation sous 7 jours pour garder l'organisation modifiable"
        ),
        billing_restricted=(
            "{tenant} : l'organisation est en lecture seule jusqu'à la "
            "régularisation dans Facturation et utilisation"
        ),
        billing_restored=(
            "{tenant} : la facturation est régularisée et l'organisation est de nouveau modifiable"
        ),
        billing_canceled=(
            "{tenant} : l'abonnement a pris fin et l'organisation est en lecture "
            "seule. Exportez ses données sous 30 jours, avant leur suppression"
        ),
        billing_trial_ending=(
            "{tenant} : l'essai gratuit se termine le {date}. L'offre {plan} "
            "démarre alors, sauf annulation dans Facturation et utilisation"
        ),
        setup_subject="Définissez votre mot de passe {app_name}",
        setup_body=(
            "Bonjour {name},\n\nVous avez été invité à rejoindre {app_name}. Définissez votre "
            "mot de passe pour commencer :\n\n{url}\n\nCe lien est utilisable une fois et "
            "expire le {expires}.\n\nSi vous n’attendiez pas cette invitation, ignorez cet e-mail."
        ),
        delivery_test_subject="Test de livraison des e-mails Lodge",
        resend_test_body=(
            "Ceci est un test de livraison des e-mails Lodge pour {tenant}.\n\n"
            "Si vous avez reçu ce message, la clé API Resend et l’adresse "
            "d’expédition sont correctement configurées."
        ),
        smtp_test_body=(
            "Ceci est un test de livraison des e-mails Lodge pour {tenant}.\n\n"
            "Si vous avez reçu ce message, les identifiants SMTP sont correctement "
            "configurés."
        ),
        personal_test_subject="Test de la messagerie personnelle Lodge",
        personal_test_body=(
            "Votre fournisseur de messagerie personnelle Lodge est correctement configuré."
        ),
    ),
    "pt-BR": EmailCopy(
        verification_subject="Confirme seu e-mail para o Lodge",
        verification_body=(
            "Confirme seu e-mail e escolha uma senha para abrir seu espaço no Lodge.\n\n"
            "{url}\n\n"
            "O link expira em {expires}. Se não fez esse pedido, ignore este "
            "e-mail."
        ),
        welcome_subject="Seu espaço no Lodge está pronto",
        welcome_body=(
            "Olá, {name}.\n\n{trial}Seu espaço no Lodge está pronto. Volte quando quiser:\n\n"
            "{url}\n\n"
            "Responda a este e-mail se tiver alguma dúvida."
        ),
        welcome_growth_trial="Seu teste de 14 dias do Growth está ativo. Não precisa de cartão.",
        welcome_free_after_trial=(
            "Este e-mail já teve um teste do Growth, então sua organização está no plano Free. "
            "Você pode escolher um plano quando quiser em Faturamento."
        ),
        reset_subject="Redefina sua senha do Lodge",
        reset_body=(
            "Use este link uma única vez para escolher uma nova senha.\n\n"
            "{url}\n\n"
            "O link expira em {expires}. Se não fez esse pedido, ignore este "
            "e-mail."
        ),
        digest_heading="Aqui está o seu resumo do Lodge:",
        digest_preferences="Você pode gerenciar suas preferências de notificação no Lodge.",
        digest_subject_one="Lodge: 1 nova atualização",
        digest_subject_many="Lodge: {count} novas atualizações",
        fallback_event="Um evento em um projeto que você acompanha.",
        project_created="Projeto criado: {name}",
        project_renamed="Projeto renomeado: {old_name} -> {new_name}",
        project_deleted="Projeto excluído: {name}",
        tag_added="Etiqueta '{label}' adicionada a {kind}",
        tag_removed="Etiqueta '{label}' removida de {kind}",
        membership_change="Alteração de associação: {verb}",
        access_request="Solicitação de acesso: {verb}",
        asset_share="Compartilhamento de ativo: {verb}",
        glossary_term="Termo do glossário {term}: {verb}",
        login_requested=(
            "{asker} pediu que você entre para {sources}. Abra Conexões no projeto para responder."
        ),
        usage_threshold="{tenant}: {metric} atingiu {threshold}% da sua franquia",
        invoice_drafted="{tenant}: o rascunho da fatura de {period} está pronto para revisão",
        billing_past_due=(
            "{tenant}: um pagamento falhou. Atualize o cartão em Faturamento e uso "
            "em até 7 dias para manter a organização editável"
        ),
        billing_restricted=(
            "{tenant}: a organização está somente leitura até o faturamento ser "
            "resolvido em Faturamento e uso"
        ),
        billing_restored=(
            "{tenant}: o faturamento foi resolvido e a organização voltou a aceitar alterações"
        ),
        billing_canceled=(
            "{tenant}: o plano terminou e a organização está somente leitura. "
            "Exporte os dados em até 30 dias; depois eles são excluídos"
        ),
        billing_trial_ending=(
            "{tenant}: a avaliação gratuita termina em {date}. O plano {plan} "
            "começa então, a menos que seja cancelado em Faturamento e uso"
        ),
        setup_subject="Defina sua senha do {app_name}",
        setup_body=(
            "Olá, {name}.\n\nVocê foi convidado para o {app_name}. Defina sua senha para "
            "começar:\n\n{url}\n\nEste link pode ser usado uma vez e expira em {expires}.\n\n"
            "Se você não esperava este convite, ignore este e-mail."
        ),
        delivery_test_subject="Teste de entrega de e-mail do Lodge",
        resend_test_body=(
            "Este é um teste de entrega de e-mail do Lodge para {tenant}.\n\n"
            "Se você recebeu esta mensagem, a chave de API do Resend e o endereço "
            "do remetente estão configurados corretamente."
        ),
        smtp_test_body=(
            "Este é um teste de entrega de e-mail do Lodge para {tenant}.\n\n"
            "Se você recebeu esta mensagem, as credenciais SMTP estão configuradas "
            "corretamente."
        ),
        personal_test_subject="Teste de e-mail pessoal do Lodge",
        personal_test_body="Seu provedor de e-mail pessoal do Lodge está configurado corretamente.",
    ),
    "ru": EmailCopy(
        verification_subject="Подтвердите адрес почты для Lodge",
        verification_body=(
            "Подтвердите почту и задайте пароль, чтобы открыть своё пространство в Lodge.\n\n"
            "{url}\n\n"
            "Ссылка действует до {expires}. Если вы её не запрашивали, "
            "проигнорируйте письмо."
        ),
        welcome_subject="Ваше пространство в Lodge готово",
        welcome_body=(
            "Здравствуйте, {name}!\n\n{trial}"
            "Ваше пространство в Lodge готово. Возвращайтесь в любое время:\n\n"
            "{url}\n\n"
            "Если у вас есть вопрос, ответьте на это письмо."
        ),
        welcome_growth_trial="Ваш 14-дневный пробный период Growth начался. Карта не нужна.",
        welcome_free_after_trial=(
            "У этого адреса уже был пробный период Growth, поэтому ваша организация на плане Free. "
            "Выбрать план можно в любое время в разделе «Оплата»."
        ),
        reset_subject="Сброс пароля Lodge",
        reset_body=(
            "Перейдите по одноразовой ссылке и выберите новый пароль.\n\n"
            "{url}\n\n"
            "Ссылка действует до {expires}. Если вы её не запрашивали, "
            "проигнорируйте письмо."
        ),
        digest_heading="Ваша сводка Lodge:",
        digest_preferences="Настроить уведомления можно в Lodge.",
        digest_subject_one="Lodge: 1 новое обновление",
        digest_subject_many="Lodge: новых обновлений — {count}",
        fallback_event="Событие в проекте, за которым вы следите.",
        project_created="Проект создан: {name}",
        project_renamed="Проект переименован: {old_name} -> {new_name}",
        project_deleted="Проект удалён: {name}",
        tag_added="Тег «{label}» добавлен к {kind}",
        tag_removed="Тег «{label}» удалён из {kind}",
        membership_change="Изменение состава участников: {verb}",
        access_request="Запрос доступа: {verb}",
        asset_share="Общий доступ к ресурсу: {verb}",
        glossary_term="Термин глоссария {term}: {verb}",
        login_requested=(
            "{asker} просит вас войти для {sources}. "
            "Откройте «Подключения» в проекте, чтобы ответить."
        ),
        usage_threshold="{tenant}: {metric} достиг {threshold}% лимита",
        invoice_drafted="{tenant}: черновик счёта за {period} готов к проверке",
        billing_past_due=(
            "{tenant}: платёж не прошёл. Обновите карту в разделе «Оплата и "
            "использование» в течение 7 дней, чтобы организация осталась доступной для изменений"
        ),
        billing_restricted=(
            "{tenant}: организация доступна только для чтения, пока оплата не "
            "будет урегулирована в разделе «Оплата и использование»"
        ),
        billing_restored=(
            "{tenant}: оплата урегулирована, организация снова доступна для изменений"
        ),
        billing_canceled=(
            "{tenant}: тариф завершён, организация доступна только для чтения. "
            "Экспортируйте данные в течение 30 дней, после этого они будут удалены"
        ),
        billing_trial_ending=(
            "{tenant}: бесплатный пробный период заканчивается {date}. Затем "
            "начнётся тариф {plan}, если не отменить его в разделе «Оплата и использование»"
        ),
        setup_subject="Установите пароль для {app_name}",
        setup_body=(
            "Здравствуйте, {name}!\n\nВас пригласили в {app_name}. Установите пароль, "
            "чтобы начать работу:\n\n{url}\n\nЭту ссылку можно использовать один раз; "
            "она действительна до {expires}.\n\nЕсли вы не ожидали этого приглашения, "
            "проигнорируйте письмо."
        ),
        delivery_test_subject="Проверка доставки почты Lodge",
        resend_test_body=(
            "Это проверка доставки почты Lodge для {tenant}.\n\nЕсли вы получили это "
            "письмо, ключ API Resend и адрес отправителя этого арендатора настроены "
            "правильно."
        ),
        smtp_test_body=(
            "Это проверка доставки почты Lodge для {tenant}.\n\nЕсли вы получили это "
            "письмо, учётные данные SMTP этого арендатора настроены правильно."
        ),
        personal_test_subject="Проверка личной почты Lodge",
        personal_test_body="Ваш личный почтовый провайдер Lodge настроен правильно.",
    ),
    "zh-CN": EmailCopy(
        verification_subject="确认您的 Lodge 邮箱",
        verification_body=(
            "确认邮箱并设置密码，即可打开您的 Lodge 工作区。\n\n"
            "{url}\n\n"
            "链接将在 {expires} 失效。如果您未提出此请求，请忽略此邮件。"
        ),
        welcome_subject="您的 Lodge 工作区已准备就绪",
        welcome_body=(
            "{name}，您好：\n\n{trial}您的 Lodge 工作区已准备就绪，随时可以回来继续：\n\n"
            "{url}\n\n"
            "如有疑问，请直接回复此邮件。"
        ),
        welcome_growth_trial="您的 14 天 Growth 试用已开启，无需绑定银行卡。",
        welcome_free_after_trial=(
            "此邮箱已使用过 Growth 试用，因此您的组织使用 Free 套餐。您可以随时在“账单”中选择套餐。"
        ),
        reset_subject="重置 Lodge 密码",
        reset_body=(
            "使用此一次性链接设置新密码。\n\n"
            "{url}\n\n"
            "链接将在 {expires} 失效。如果您未提出此请求，请忽略此邮件。"
        ),
        digest_heading="这是您的 Lodge 摘要：",
        digest_preferences="您可以在 Lodge 中管理通知偏好设置。",
        digest_subject_one="Lodge：1 项新更新",
        digest_subject_many="Lodge：{count} 项新更新",
        fallback_event="您关注的项目中发生了一个事件。",
        project_created="项目已创建：{name}",
        project_renamed="项目已重命名：{old_name} -> {new_name}",
        project_deleted="项目已删除：{name}",
        tag_added="标签“{label}”已添加到 {kind}",
        tag_removed="标签“{label}”已从 {kind} 移除",
        membership_change="成员变更：{verb}",
        access_request="访问请求：{verb}",
        asset_share="资产共享：{verb}",
        glossary_term="术语表条目 {term}：{verb}",
        login_requested="{asker} 请你为 {sources} 登录。在项目中打开“连接”进行回复。",
        usage_threshold="{tenant}：{metric} 已达到额度的 {threshold}%",
        invoice_drafted="{tenant}：{period} 的账单草稿已可供审核",
        billing_past_due=(
            "{tenant}：付款失败。请在 7 天内于“账单与用量”中更新银行卡，以保持组织可编辑"
        ),
        billing_restricted=("{tenant}：在“账单与用量”中解决账单问题之前，组织为只读"),
        billing_restored=("{tenant}：账单问题已解决，组织已恢复可编辑"),
        billing_canceled=(
            "{tenant}：套餐已结束，组织为只读。请在 30 天内导出数据，之后数据将被删除"
        ),
        billing_trial_ending=(
            "{tenant}：免费试用将于 {date} 结束。届时将开始 {plan} 套餐，除非在“账单与用量”中取消"
        ),
        setup_subject="设置您的 {app_name} 密码",
        setup_body=(
            "{name}，您好：\n\n您已受邀加入 {app_name}。请设置密码以开始使用：\n\n"
            "{url}\n\n此链接只能使用一次，并将于 {expires} 过期。\n\n"
            "如果您未预期收到此邀请，可以忽略此邮件。"
        ),
        delivery_test_subject="Lodge 邮件投递测试",
        resend_test_body=(
            "这是 {tenant} 的 Lodge 邮件投递测试。\n\n"
            "如果您收到此邮件，表示该租户的 Resend API 密钥和发件地址配置正确。"
        ),
        smtp_test_body=(
            "这是 {tenant} 的 Lodge 邮件投递测试。\n\n"
            "如果您收到此邮件，表示该租户的 SMTP 凭据配置正确。"
        ),
        personal_test_subject="Lodge 个人邮件测试",
        personal_test_body="您的 Lodge 个人邮件服务商已正确配置。",
    ),
    "zh-TW": EmailCopy(
        verification_subject="確認您的 Lodge 電子郵件地址",
        verification_body=(
            "確認電子郵件地址並設定密碼，即可開啟您的 Lodge 工作區。\n\n"
            "{url}\n\n"
            "連結將於 {expires} 失效。如果您未提出此要求，請忽略此郵件。"
        ),
        welcome_subject="您的 Lodge 工作區已準備就緒",
        welcome_body=(
            "{name}，您好：\n\n{trial}您的 Lodge 工作區已準備就緒，隨時可以回來繼續：\n\n"
            "{url}\n\n"
            "如有疑問，請直接回覆此郵件。"
        ),
        welcome_growth_trial="您的 14 天 Growth 試用已開啟，無需綁定信用卡。",
        welcome_free_after_trial=(
            "此電子郵件已使用過 Growth 試用，因此您的組織使用 Free 方案。"
            "您可以隨時在「帳單」中選擇方案。"
        ),
        reset_subject="重設 Lodge 密碼",
        reset_body=(
            "使用此一次性連結設定新密碼。\n\n"
            "{url}\n\n"
            "連結將於 {expires} 失效。如果您未提出此要求，請忽略此郵件。"
        ),
        digest_heading="這是您的 Lodge 摘要：",
        digest_preferences="您可以在 Lodge 中管理通知偏好設定。",
        digest_subject_one="Lodge：1 項新更新",
        digest_subject_many="Lodge：{count} 項新更新",
        fallback_event="您關注的專案中發生了一個事件。",
        project_created="專案已建立：{name}",
        project_renamed="專案已重新命名：{old_name} -> {new_name}",
        project_deleted="專案已刪除：{name}",
        tag_added="標籤「{label}」已新增至 {kind}",
        tag_removed="標籤「{label}」已從 {kind} 移除",
        membership_change="成員資格變更：{verb}",
        access_request="存取要求：{verb}",
        asset_share="資產分享：{verb}",
        glossary_term="詞彙表詞彙 {term}：{verb}",
        login_requested="{asker} 請你為 {sources} 登入。在專案中開啟「連線」進行回覆。",
        usage_threshold="{tenant}：{metric} 已達到額度的 {threshold}%",
        invoice_drafted="{tenant}：{period} 的帳單草稿已可供審核",
        billing_past_due=(
            "{tenant}：付款失敗。請在 7 天內於「帳單與用量」中更新信用卡，以維持組織可編輯"
        ),
        billing_restricted=("{tenant}：在「帳單與用量」中解決帳單問題之前，組織為唯讀"),
        billing_restored=("{tenant}：帳單問題已解決，組織已恢復可編輯"),
        billing_canceled=(
            "{tenant}：方案已結束，組織為唯讀。請在 30 天內匯出資料，之後資料將被刪除"
        ),
        billing_trial_ending=(
            "{tenant}：免費試用將於 {date} 結束。屆時將開始 {plan} 方案，除非在「帳單與用量」中取消"
        ),
        setup_subject="設定您的 {app_name} 密碼",
        setup_body=(
            "{name}，您好：\n\n您已受邀加入 {app_name}。請設定密碼以開始使用：\n\n"
            "{url}\n\n此連結只能使用一次，並將於 {expires} 到期。\n\n"
            "如果您未預期收到此邀請，可以忽略此郵件。"
        ),
        delivery_test_subject="Lodge 電子郵件投遞測試",
        resend_test_body=(
            "這是 {tenant} 的 Lodge 電子郵件投遞測試。\n\n"
            "如果您收到此郵件，表示此租戶的 Resend API 金鑰和寄件者地址設定正確。"
        ),
        smtp_test_body=(
            "這是 {tenant} 的 Lodge 電子郵件投遞測試。\n\n"
            "如果您收到此郵件，表示此租戶的 SMTP 認證資訊設定正確。"
        ),
        personal_test_subject="Lodge 個人電子郵件測試",
        personal_test_body="您的 Lodge 個人電子郵件服務商已正確設定。",
    ),
}


def email_copy(locale: str | None) -> EmailCopy:
    return _COPY.get(locale if locale in SUPPORTED_LOCALES else FALLBACK_LOCALE, _COPY["en"])


__all__ = ["EmailCopy", "email_copy"]
