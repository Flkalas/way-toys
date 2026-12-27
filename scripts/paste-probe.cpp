// Test-only Qt producer/consumer; all clipboard contents are fixed fixtures.
#include <QApplication>
#include <QClipboard>
#include <QCryptographicHash>
#include <QFile>
#include <QImage>
#include <QJsonDocument>
#include <QJsonObject>
#include <QKeyEvent>
#include <QLabel>
#include <QMimeData>
#include <QTextEdit>
#include <QVBoxLayout>
#include <QWidget>

class Probe : public QWidget {
public:
    QTextEdit* editor;
    QString output;
    bool insertText;
    explicit Probe(QString path, bool insertText = false) : output(std::move(path)), insertText(insertText) {
        setWindowTitle("WaytoysPasteProbe");
        auto* layout=new QVBoxLayout(this);
        layout->addWidget(new QLabel(QString::fromUtf8("Ctrl+1 텍스트 복사 · Ctrl+2 이미지 복사 · Ctrl+3 민감 표시 · Ctrl+V 검사")));
        editor=new QTextEdit;
        if (insertText) {
            connect(editor, &QTextEdit::textChanged, this, [this] {
                recordText(editor->toPlainText().toUtf8());
            });
        } else {
            editor->setPlainText(QString::fromUtf8("Waytoys clipboard 한글 확인\n두 번째 줄 · 27"));
        }
        layout->addWidget(editor);
        editor->setFocus();
        resize(600,280);
    }
    void record(const QJsonObject& result) {
        QFile file(output);
        if (file.open(QIODevice::Append)) file.write(QJsonDocument(result).toJson(QJsonDocument::Compact) + '\n');
    }
    void recordText(const QByteArray& value) {
        auto hash = QCryptographicHash::hash(value, QCryptographicHash::Sha256).toHex();
        record({{"kind", "text"}, {"bytes", value.size()}, {"sha256", QString(hash)}});
    }
    bool eventFilter(QObject*,QEvent* event) override {
        if(event->type()!=QEvent::KeyPress) return false;
        auto* key=static_cast<QKeyEvent*>(event);
        if(!(key->modifiers()&Qt::ControlModifier)) return false;
        auto* clipboard=QApplication::clipboard();
        if(key->key()==Qt::Key_1){editor->selectAll();editor->copy();return true;}
        if(key->key()==Qt::Key_2){
            QImage image(96,64,QImage::Format_RGBA8888);
            for(int y=0;y<64;y++) for(int x=0;x<96;x++) image.setPixelColor(x,y,QColor(x<48?211:56,y<32?47:142,60));
            clipboard->setImage(image);return true;
        }
        if(key->key()==Qt::Key_3){auto* mime=new QMimeData;mime->setText("DO_NOT_SAVE_TEST_SECRET_27");mime->setData("x-kde-passwordManagerHint","secret");clipboard->setMimeData(mime);return true;}
        if (key->key() == Qt::Key_4 || key->key() == Qt::Key_5) {
            // Request the original MIME representation as well as checking
            // the decoded image delivered by a real Ctrl+V.
            const auto mime = key->key() == Qt::Key_4 ? QStringLiteral("image/png") : QStringLiteral("image/jpeg");
            const auto encoded = clipboard->mimeData()->data(mime);
            const auto hash = QCryptographicHash::hash(encoded, QCryptographicHash::Sha256).toHex();
            record({{"kind", "encoded"}, {"mime", mime}, {"bytes", encoded.size()}, {"sha256", QString(hash)}});
            return true;
        }
        if(key->key()==Qt::Key_V && !insertText){
            if(clipboard->mimeData()->hasImage()){
                auto image=clipboard->image().convertToFormat(QImage::Format_RGBA8888);
                QByteArray pixels;for(int y=0;y<image.height();y++)pixels.append(reinterpret_cast<const char*>(image.constScanLine(y)),image.width()*4);
                record({{"kind","image"},{"width",image.width()},{"height",image.height()},{"sha256",QString(QCryptographicHash::hash(pixels,QCryptographicHash::Sha256).toHex())}});
            } else {
                recordText(clipboard->text().toUtf8());
            }
            return true;
        }
        return false;
    }
};
int main(int argc, char **argv) {
    QApplication app(argc, argv);
    QApplication::setDesktopFileName("org.waytoys.PasteProbe");
    if (argc != 2 && (argc != 3 || QString::fromLocal8Bit(argv[2]) != "--insert-text")) return 2;
    Probe probe(QString::fromLocal8Bit(argv[1]), argc == 3);
    app.installEventFilter(&probe);
    probe.show();
    return app.exec();
}
