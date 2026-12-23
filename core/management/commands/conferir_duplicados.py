"""Lista compras, vendas e pagamentos gravados em dobro (ex.: clique duplo em Salvar).

Só lê o banco. Uso: python manage.py conferir_duplicados
"""
from django.core.management.base import BaseCommand

from core.models import Compra, Pagamento, Venda
from core.templatetags.filtros import moeda

# Registros seguidos (ids vizinhos) com estes campos iguais são suspeitos
REGRAS = [
    (Compra.objects.all(), ('data', 'valor_total', 'observacoes'),
     lambda c: f"Compra de {c.data:%d/%m/%Y}, R$ {moeda(c.valor_total)}"),
    (Venda.objects.select_related('cliente'), ('cliente_id', 'data', 'total', 'forma_pagamento'),
     lambda v: f"Venda para {v.cliente.nome} em {v.data:%d/%m/%Y}, R$ {moeda(v.total)} ({v.get_forma_pagamento_display()})"),
    (Pagamento.objects.select_related('venda__cliente'), ('venda_id', 'data', 'valor'),
     lambda p: f"Pagamento de {p.venda.cliente.nome} em {p.data:%d/%m/%Y}, R$ {moeda(p.valor)}"),
]


def suspeitos():
    """[(descrição, id1, id2)] de registros seguidos idênticos."""
    achados = []
    for queryset, campos, descrever in REGRAS:
        registros = list(queryset.order_by('id'))
        for anterior, atual in zip(registros, registros[1:]):
            if all(getattr(anterior, c) == getattr(atual, c) for c in campos):
                achados.append((descrever(atual), anterior.id, atual.id))
    return achados


class Command(BaseCommand):
    help = 'Lista compras, vendas e pagamentos que parecem ter sido gravados duas vezes (só leitura).'

    def handle(self, *args, **options):
        achados = suspeitos()
        if not achados:
            self.stdout.write(self.style.SUCCESS('Nenhum registro duplicado encontrado.'))
            return
        self.stdout.write(self.style.WARNING(f'{len(achados)} possível(is) duplicado(s):'))
        for descricao, id1, id2 in achados:
            self.stdout.write(f'  - {descricao}  [nº {id1} e nº {id2}]')
        self.stdout.write('Confira se foram mesmo registrados duas vezes antes de excluir algum.')
