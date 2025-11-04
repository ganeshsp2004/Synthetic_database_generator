from flask import Flask, request, render_template, request, Response
import csv
from io import StringIO
import mysql.connector
import json
import random
from faker import Faker
from openai import AzureOpenAI
import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()
app = Flask(__name__)
fake = Faker()

OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')
OPENAI_API_VERSION = os.getenv('OPENAI_API_VERSION')
OPENAI_AZURE_ENDPOINT = os.getenv('OPENAI_AZURE_ENDPOINT')

# Initialize OpenAI client
client = AzureOpenAI(
    api_key=OPENAI_API_KEY,
    api_version=OPENAI_API_VERSION,
    azure_endpoint=OPENAI_AZURE_ENDPOINT
)

# Functions definition
functions = [
    {
        "name": "generate_create_table_statements",
        "type": "function",
        "description": "Create table statements in MySQL for each table in the use case",
        "parameters": {
            "type": "object",
            "properties": {
                "tables": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "create table statements": {
                                "type": "string",
                                "description": "Create table statements in MySQL for each table in the use case"
                            }
                        },
                        "required": ["create table statements"]
                    }
                }
            },
            "required": ["tables"]
        }
    }
]

# Global variables for storing generated data
table_primary_keys = {}
foreign_keys = {}
data_list = {}
generated_primary_keys = {}
generated_not_null_data = {}

# Data type list for parsing column details
data_type_list = [
    "INT",
    "FLOAT", "DOUBLE", "DECIMAL", "NUMERIC",
    "DATE", "TIME", "YEAR",
    "VARCHAR", "BINARY",
    "TEXT",
    "BIT", "ENUM", "SET",
    "GEOMETRY", "POINT", "LINESTRING", "POLYGON",
    "JSON"
]

@app.route('/', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        user_input = request.form['use_case']
        count = int(request.form['count'])  # Get count from form input
        
        # Prepare message for OpenAI API
        message = [
            {"role": "system",
             "content": "You are an intelligent AI assistant, take this as an example: 'CREATE TABLE Hospital (\n  hospital_id INT PRIMARY KEY,\n  name VARCHAR(255) NOT NULL,\n  address VARCHAR(255) NOT NULL,\n  phone_number VARCHAR(20) NOT NULL\n);', 'CREATE TABLE Doctor (\n  doctor_id INT PRIMARY KEY,\n  name VARCHAR(255) NOT NULL,\n  specialization VARCHAR(255) NOT NULL,\n  hospital_id INT,\n  FOREIGN KEY (hospital_id) REFERENCES Hospital(hospital_id)\n);', 'CREATE TABLE Patient (\n  patient_id INT PRIMARY KEY,\n  name VARCHAR(255) NOT NULL,\n  age INT NOT NULL,\n  gender VARCHAR(10) NOT NULL,\n  phone_number VARCHAR(20) NOT NULL,\n  address VARCHAR(255) NOT NULL\n);', 'CREATE TABLE Appointment (\n  appointment_id INT PRIMARY KEY,\n  doctor_id INT,\n  patient_id INT,\n  appointment_date DATE NOT NULL,\n  appointment_time TIME NOT NULL,\n  FOREIGN KEY (doctor_id) REFERENCES Doctor(doctor_id),\n  FOREIGN KEY (patient_id) REFERENCES Patient(patient_id)\n);', 'CREATE TABLE Prescription (\n  prescription_id INT PRIMARY KEY,\n  doctor_id INT,\n  patient_id INT,\n  prescription_date DATE NOT NULL,\n  prescription_details TEXT NOT NULL,\n  FOREIGN KEY (doctor_id) REFERENCES Doctor(doctor_id),\n  FOREIGN KEY (patient_id) REFERENCES Patient(patient_id)\n);' and your task is to generate create table statements containing constraints such as primary key, foreign keys and other columns as not null in MySQL for each table in the use case"},
            {"role": "user", "content": user_input}
        ]
        
        # Call OpenAI API
        response = client.chat.completions.create(
            model='gpt35',
            messages=message,
            temperature=0.0,
            functions=functions
        )

        generated_create_table_statements = response.choices[0].message.function_call.arguments

        # Parse JSON to extract individual create table statements
        tables_info = json.loads(generated_create_table_statements)
        create_table_statements = [table['create table statements'] for table in tables_info['tables']]
        
        # Print create table statements
        print("\nGenerated Create Table Statements:")
        for statement in create_table_statements:
            print(statement)
            print()

        # Retrieve database configuration from environment variables
        DATABASE_HOST = os.getenv('DATABASE_HOST')
        DATABASE_USER = os.getenv('DATABASE_USER')
        DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD')
        # Connect to MySQL database
        conn = mysql.connector.connect(host=DATABASE_HOST, user=DATABASE_USER, password=DATABASE_PASSWORD)
        my_cursor = conn.cursor()

        # Prepare and execute database creation and selection
        database_name = user_input.replace(' ', '_').lower()
        my_cursor.execute(f"CREATE DATABASE IF NOT EXISTS {database_name}")
        print(f"Database '{database_name}' created or already exists.")
        my_cursor.execute(f"USE {database_name}")

        for statement in create_table_statements:
            print(f"Executing: {statement}")
            my_cursor.execute(statement)
        conn.commit()

        print(f"All create table statements executed successfully in '{database_name}' database.")

        for statement in create_table_statements:
            parse_create_table_statement(statement, count)

        # Generate fake data
        generate_fake_data(count)

        # Generate and execute INSERT statements
        generate_insert_statements(my_cursor, count)

        generate_and_insert_foreign_keys(my_cursor, count)

        conn.commit()
        my_cursor.close()
        conn.close()

        # Fetch table information from the database
        table_info = fetch_table_information(user_input.replace(' ', '_').lower(), database_name)

        # Render template with table information
        return render_template('database_index.html', tables=table_info, database_name=database_name)

    return render_template('form_index.html')

@app.route('/download_csv/<database_name>/<table_name>', methods=['GET'])
def download_csv(database_name, table_name):
    # Fetch table data from the database
    table_data = fetch_table_data(database_name, table_name)

    # Generate CSV content
    csv_data = StringIO()
    csv_writer = csv.writer(csv_data)
    
    # Write headers
    csv_writer.writerow([column['column_name'] for column in table_data['columns']])
    
    # Write rows
    for row in table_data['data']:
        csv_writer.writerow([row[column['column_name']] for column in table_data['columns']])

    # Prepare CSV response
    csv_output = csv_data.getvalue()
    csv_data.close()
    response = Response(
        csv_output,
        headers={
            "Content-Disposition": f"attachment; filename={table_name}.csv"
        },
        mimetype='text/csv'
    )
    return response



def parse_create_table_statement(statement, count):
    global table_primary_keys, foreign_keys, data_list
    
    # Extract table name
    table_name_start = statement.index("CREATE TABLE") + len("CREATE TABLE")
    table_name_end = statement.index("(")
    table_name = statement[table_name_start:table_name_end].strip()

    # Initialize table primary keys and foreign keys dictionaries
    table_primary_keys[table_name] = {}
    foreign_keys[table_name] = []

    # Split statement by lines
    statement_lines = statement.split("\n")

    final_list = []
    # Process each line in the CREATE TABLE statement
    for line in statement_lines:
        line = line.strip()
        if "CREATE TABLE" in line:
            continue
        elif not line or line.endswith(");"):
            continue
        elif "FOREIGN KEY" in line:
            # Extract child column, parent table name, and parent primary key column
            foreign_key_start = line.index("(") + 1
            foreign_key_end = line.index(")")
            child_column = line[foreign_key_start:foreign_key_end].strip()
            references_start = line.index("REFERENCES") + len("REFERENCES")
            references_end = line.rindex("(")
            parent_table_name = line[references_start:references_end].strip()
            parent_primary_key_start = line.rindex("(") + 1
            parent_primary_key_end = line.rindex(")")
            parent_primary_key_column = line[parent_primary_key_start:parent_primary_key_end].strip()
            
            # Store foreign key information
            foreign_keys[table_name].append((child_column, parent_table_name, parent_primary_key_column))
            
            # Ensure child column has valid data from parent primary keys
            if table_name in generated_not_null_data and parent_table_name in generated_primary_keys:
                parent_primary_keys = generated_primary_keys[parent_table_name][parent_primary_key_column]["values"]
                generated_not_null_data.setdefault(table_name, {})[child_column] = [random.choice(parent_primary_keys) for _ in range(count)]

        else:
            final_list.append(line)

    # Process final_list to parse column details
    for line in final_list:
        parse_column_details(line, table_name, count)


def parse_column_details(line, table_name, count):
    global table_primary_keys, foreign_keys, data_list, generated_primary_keys, generated_not_null_data

    # Extract column details
    column_name = None
    data_type = None
    constraint = None
    for dtype in data_type_list:
        if dtype in line:
            parts = line.split(dtype, 1)
            column_name = parts[0].strip()
            data_type = dtype.strip()
            constraint = parts[1].strip() if len(parts) > 1 else ""

    # Store column details in data_list
    if table_name in data_list:
        data_list[table_name].append({
            "column_name": column_name,
            "data_type": data_type,
            "constraint": constraint
        })
    else:
        data_list[table_name] = [{
            "column_name": column_name,
            "data_type": data_type,
            "constraint": constraint
        }]

    # Handle PRIMARY KEY to generate unique keys
    if "PRIMARY KEY" in line:
        # Function to generate unique primary keys
        generated_values = []
        while len(generated_values) < count:  # Adjust count as needed
            if data_type.startswith("INT"):
                generated_value = fake.unique.random_int()
            elif data_type.startswith("VARCHAR"):
                generated_value = fake.unique.name()
            else:
                generated_value = None
            if generated_value not in table_primary_keys[table_name].get(column_name, []):
                table_primary_keys[table_name].setdefault(column_name, []).append(generated_value)
                generated_values.append(generated_value)

        # Store data type, constraint, and generated keys for the primary key column
        table_primary_keys[table_name][column_name] = {
            "data_type": data_type,
            "constraint": constraint,
            "values": generated_values
        }

        # Store generated primary keys for this table
        generated_primary_keys[table_name] = table_primary_keys[table_name]

        # Store generated primary keys in generated_not_null_data for INSERT statements
        generated_not_null_data.setdefault(table_name, {})[column_name] = generated_values
    # Handle NOT NULL to generate data based on data type
    elif "NOT NULL" in constraint:
        # Initialize generated data dictionary
        generated_data = {}

        # Generate data based on data type
        if data_type.startswith("INT"):
            if "age" in column_name:
                generated_data[column_name] = [fake.random_int(1, 80) for _ in range(count)]
            else:
                generated_data[column_name] = [fake.random_int() for _ in range(count)]

        elif data_type.startswith("FLOAT") or data_type.startswith("DOUBLE") or data_type.startswith("DECIMAL") or data_type.startswith("NUMERIC"):
            precision = random.randint(1, 10)
            scale = random.randint(0, precision)
            generated_values = []
            for _ in range(count):
                generated_value = round(fake.random_number(digits=precision, fix_len=False) / (10 ** scale), scale)
                generated_values.append(generated_value)
            generated_data[column_name] = generated_values

        elif data_type.startswith("DATE"):
            generated_data[column_name] = [fake.date() for _ in range(count)]

        elif data_type.startswith("TIME"):
            generated_data[column_name] = [fake.time() for _ in range(count)]

        elif data_type.startswith("DATETIME"):
            generated_data[column_name] = [fake.date_time_this_decade() for _ in range(count)]

        elif data_type.startswith("YEAR"):
            generated_data[column_name] = [fake.year() for _ in range(count)]

        elif data_type.startswith("VARCHAR"):
            # Handle various VARCHAR scenarios
            generated_values = []
            for _ in range(count):
                if "name" in column_name:
                    generated_values.append(fake.name())
                elif "phone" in column_name:
                    generated_values.append(fake.random_int(min=6000000000, max=9999999999))
                elif "gender" in column_name:
                    generated_values.append(fake.passport_gender())
                elif "email" in column_name:
                    generated_values.append(fake.email())
                elif "first_name" in column_name:
                    generated_values.append(fake.first_name())
                elif "last_name" in column_name:
                    generated_values.append(fake.last_name())
                elif "username" in column_name:
                    generated_values.append(fake.user_name())
                elif "password" in column_name:
                    generated_values.append(fake.password())
                elif "specialization" in column_name:
                    generated_values.append(fake.job())
                elif "company" in column_name:
                    generated_values.append(fake.company())
                elif "website" in column_name:
                    generated_values.append(fake.url())
                elif "file_name" in column_name:
                    generated_values.append(fake.file_name())
                elif "color" in column_name:
                    generated_values.append(fake.color())
                elif "address" in column_name:
                    generated_values.append(fake.address())
                elif "building_name" in column_name:
                    generated_values.append(fake.building_name())
                elif "country" in column_name:
                    generated_values.append(fake.country())
                elif "department" in column_name:
                    generated_values.append(fake.job())
                elif "state" in column_name:
                    generated_values.append(fake.state())
                elif "location" in column_name:
                    generated_values.append(fake.street_name())
                elif "grade" in column_name:
                    generated_values.append(fake.random_int(min=0, max=99))
                else:
                    generated_values.append(fake.word())
            generated_data[column_name] = generated_values

        elif data_type.startswith("TEXT"):
            generated_data[column_name] = [fake.sentence(nb_words=10) for _ in range(count)]

        elif data_type.startswith("BIT"):
            generated_data[column_name] = [random.choice([0, 1]) for _ in range(count)]

        elif "ENUM" in line:
            enum_values_start = line.index("(") + 1
            enum_values_end = line.index(")")
            enum_values_str = line[enum_values_start:enum_values_end].strip()
            enum_values = [value.strip().strip("'") for value in enum_values_str.split(",")]
            generated_data[column_name] = [random.choice(enum_values) for _ in range(count)]

        elif data_type.startswith("SET"):
            set_values = ["value1", "value2", "value3"]
            generated_values = []
            for _ in range(count):
                num_values = random.randint(1, len(set_values))
                generated_values.append(",".join(random.sample(set_values, num_values)))
            generated_data[column_name] = generated_values

        elif data_type.startswith("GEOMETRY"):
            generated_data[column_name] = ["GEOMETRY" for _ in range(count)]

        elif data_type.startswith("POINT") or data_type.startswith("LINESTRING") or data_type.startswith("POLYGON"):
            generated_data[column_name] = [f"{data_type}(GENERATED GEOMETRY)" for _ in range(count)]

        elif data_type.startswith("JSON"):
            generated_data[column_name] = ["JSON object" for _ in range(count)]

        # Handle if the column is also a FOREIGN KEY
        if column_name in [fk[0] for fk in foreign_keys[table_name]]:
            for fk in foreign_keys[table_name]:
                if fk[0] == column_name:
                    _, parent_table_name, parent_primary_key_column = fk
                    parent_primary_keys = generated_primary_keys[parent_table_name][parent_primary_key_column]["values"]
                    generated_data[column_name] = [random.choice(parent_primary_keys) for _ in range(count)]

        # Store generated data
        generated_not_null_data.setdefault(table_name, {}).update(generated_data)
        print(f"Table: {table_name}, Column: {column_name}, Data Type: {data_type}, Constraint: NOT NULL, Generated Data: {generated_data[column_name]}")

    elif "FOREIGN KEY" in line:
        # Handle FOREIGN KEY to generate appropriate data
        for element in foreign_keys[table_name]:
            if element[0] == column_name:
                child_column, parent_table_name, parent_primary_key_column = element
                parent_primary_keys = generated_primary_keys[parent_table_name][parent_primary_key_column]["values"]
                generated_values = [random.choice(parent_primary_keys) for _ in range(count)]
                generated_not_null_data[table_name][column_name] = generated_values
                print(f"Table: {table_name}, Column: {column_name}, Data Type: {generated_primary_keys[parent_table_name][parent_primary_key_column]['data_type']}, Constraint: FOREIGN KEY, Generated Data: {generated_values}")

def generate_fake_data(count):
    global generated_not_null_data

    for table_name, columns in data_list.items():
        for column_info in columns:
            column_name = column_info['column_name']
            data_type = column_info['data_type']
            constraint = column_info['constraint']

            if "NOT NULL" in constraint and column_name not in generated_not_null_data[table_name]:
                parse_column_details(f"{column_name} {data_type} {constraint}", table_name, count)

def generate_insert_statements(cursor, count):
    global generated_not_null_data, data_list
    
    for table_name, columns in data_list.items():
        column_names = [column['column_name'] for column in columns]
        insert_template = f"INSERT INTO {table_name} ({', '.join(column_names)}) VALUES ({', '.join(['%s'] * len(column_names))})"
        
        # Retrieve generated data for the table
        table_data = generated_not_null_data.get(table_name, {})
        
        # Prepare data for insertion
        data_to_insert = []
        for i in range(count):
            values = []
            for column_name in column_names:
                if column_name in table_data and len(table_data[column_name]) > i:
                    values.append(table_data[column_name][i])
                else:
                    values.append(None)  # Handle optional columns or defaults

            data_to_insert.append(tuple(values))

        # Execute insert statements
        cursor.executemany(insert_template, data_to_insert)
        print(f"Inserted {len(data_to_insert)} rows into table '{table_name}'")

    print("Insert statements generated and executed successfully.")

def generate_and_insert_foreign_keys(cursor, count):
    global generated_not_null_data, foreign_keys
    
    for table_name, fk_list in foreign_keys.items():
        for child_column, parent_table_name, parent_primary_key_column in fk_list:
            parent_primary_keys = generated_primary_keys[parent_table_name][parent_primary_key_column]["values"]
            
            # Shuffle parent_primary_keys to randomize the selection
            random.shuffle(parent_primary_keys)
            
            # Update the generated_not_null_data with random parent primary key values
            generated_not_null_data.setdefault(table_name, {})[child_column] = []
            
            # Construct the SQL statement to update child column with random parent primary key values
            sql = f"UPDATE {table_name} SET {child_column} = %s WHERE {child_column} IS NULL LIMIT 1"
            
            try:
                # Execute the update statement for each row in the child table
                for i in range(count):
                    value = parent_primary_keys[i % len(parent_primary_keys)]  # Use modulus to cycle through parent keys
                    cursor.execute(sql, (value,))
                    generated_not_null_data[table_name][child_column].append(value)
                    print(f"Executed: {sql}")
            except mysql.connector.Error as err:
                print(f"Error executing {sql}: {err}")


def get_foreign_keys_data(table_name):
    foreign_keys_data = {}
    for element in foreign_keys[table_name]:
        child_column, parent_table_name, parent_primary_key_column = element
        parent_primary_keys = generated_primary_keys[parent_table_name][parent_primary_key_column]["values"]
        foreign_keys_data[child_column] = parent_primary_keys
    return foreign_keys_data

def fetch_table_information(database_name, table_name):
     # Retrieve database configuration from environment variables
    DATABASE_HOST = os.getenv('DATABASE_HOST')
    DATABASE_USER = os.getenv('DATABASE_USER')
    DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD')

    conn = mysql.connector.connect(
        host=DATABASE_HOST,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=database_name
    )
    cursor = conn.cursor(dictionary=True)

    # Fetch table names
    cursor.execute("SHOW TABLES")
    tables = [table['Tables_in_' + database_name] for table in cursor.fetchall()]

    table_info = []

    # Fetch columns and data for each table
    for table_name in tables:
        table_data = {
            "table_name": table_name,
            "columns": [],
            "data": []
        }

        # Fetch column names and data types
        cursor.execute(f"DESCRIBE {table_name}")
        columns_info = cursor.fetchall()
        for column in columns_info:
            table_data["columns"].append({
                "column_name": column["Field"],
                "data_type": column["Type"]
            })

        # Fetch all data from the table
        cursor.execute(f"SELECT * FROM {table_name}")
        table_data["data"] = cursor.fetchall()

        table_info.append(table_data)

    cursor.close()
    conn.close()

    return table_info

def fetch_table_data(database_name, table_name):
    # Retrieve database configuration from environment variables
    DATABASE_HOST = os.getenv('DATABASE_HOST')
    DATABASE_USER = os.getenv('DATABASE_USER')
    DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD')

    conn = mysql.connector.connect(
        host=DATABASE_HOST,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=database_name
    )
    cursor = conn.cursor(dictionary=True)

    # Fetch column names and data types
    cursor.execute(f"DESCRIBE {table_name}")
    columns_info = cursor.fetchall()
    columns = [{"column_name": column["Field"]} for column in columns_info]

    # Fetch all data from the table
    cursor.execute(f"SELECT * FROM {table_name}")
    data = cursor.fetchall()

    cursor.close()
    conn.close()

    return {"table_name": table_name, "columns": columns, "data": data}


if __name__ == '__main__':
    app.run(debug=True)