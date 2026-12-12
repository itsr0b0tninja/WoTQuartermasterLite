"""Official external test module; no game data or gameplay functionality."""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox
from PySide6.QtCore import Qt

def double(value):
    if type(value) is not int:
        raise ValueError('Expected an integer')
    return value*2

def register(context):
    context.register_function('double',double)
    context.register_page('Module Test',lambda:page(context))
    context.on_shutdown(lambda:context.log('Shutdown'))
    context.log('Registered')

def page(context):
    widget=QWidget(); layout=QVBoxLayout(widget)
    layout.setContentsMargins(20,20,20,20)
    info=context.info()
    title=QLabel('Dummy Test Module'); title.setObjectName('heading')
    layout.addWidget(title)
    status=QLabel('Loaded'); status.setObjectName('accent'); layout.addWidget(status)
    for key,value in (
        ('Module version',info['version']),('Module API',str(info['module_api'])),
        ('Integrity',info['integrity']),('Dependencies','None' if not info['dependencies'] else str(len(info['dependencies'])))):
        row=QHBoxLayout(); row.addWidget(QLabel(key)); row.addStretch(); row.addWidget(QLabel(value)); layout.addLayout(row)
    heading=QLabel('Functionality test'); heading.setObjectName('subheading'); layout.addWidget(heading)
    row=QHBoxLayout()
    value=QSpinBox(); value.setObjectName('dummyValue'); value.setRange(-1000000,1000000); value.setValue(0)
    button=QPushButton('Double value'); button.setObjectName('dummyDouble')
    row.addWidget(value); row.addWidget(button); layout.addLayout(row)
    layout.addWidget(QLabel('Calculation result'))
    result=QLabel('—'); result.setObjectName('dummyResult'); layout.addWidget(result)
    layout.addWidget(QLabel('Successful test operations'))
    operations=context.preferences().get('operations',0)
    if type(operations) is not int or operations<0: operations=0
    count=QLabel(str(operations)); count.setObjectName('dummyCount'); layout.addWidget(count)
    reset=QPushButton('Reset test'); reset.setObjectName('dummyReset'); layout.addWidget(reset)
    def run():
        answer=context.service('double',value.value())
        next_count=int(count.text())+1
        context.set_preference('operations',next_count)
        result.setText(str(answer)); count.setText(str(next_count))
        context.log('Calculation successful')
    def clear():
        context.set_preference('operations',0); count.setText('0'); result.setText('—')
    button.clicked.connect(context.guard(run)); reset.clicked.connect(context.guard(clear))
    layout.addStretch()
    return widget
